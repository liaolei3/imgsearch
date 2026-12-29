"""HTTP 服务：只监听 127.0.0.1，带一次性令牌；提供 JSON 接口、缩略图/原图与静态页面。"""

from __future__ import annotations

import datetime as dt
import logging
import os
import subprocess
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, downloader, paths
from .app import App
from .model import ModelRunner
from .store import thumb_path

log = logging.getLogger(__name__)

COOKIE = "imgsearch_token"


class FolderIn(BaseModel):
    path: str


class SettingsIn(BaseModel):
    threads: int | None = None
    strict_ratio: float | None = None
    strict_min: float | None = None
    open_browser_on_start: bool | None = None


class ClearIn(BaseModel):
    what: str  # index | thumbs | all


class PathIn(BaseModel):
    path: str | None = None


def _parse_date(s: str | None) -> float | None:
    if not s:
        return None
    s = s.strip()
    if s.replace(".", "", 1).isdigit():
        return float(s)
    try:
        d = dt.datetime.strptime(s[:10], "%Y-%m-%d")
    except ValueError:
        return None
    return d.timestamp()


def _parse_ids(s: str | None) -> list[int] | None:
    if not s:
        return None
    ids = [int(x) for x in s.split(",") if x.strip().isdigit()]
    return ids or None


def _parse_exts(s: str | None) -> list[str] | None:
    if not s:
        return None
    exts = [("." + x.strip().lstrip(".")).lower() for x in s.split(",") if x.strip()]
    return exts or None


def pick_folder_dialog() -> str | None:
    """弹出系统文件夹选择框；取消返回 None。"""
    import tkinter
    from tkinter import filedialog

    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        return filedialog.askdirectory(title="选择要索引的文件夹", mustexist=True) or None
    finally:
        root.destroy()


def create_app(app: App, token: str, port: int) -> FastAPI:
    api = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    api.state.app_ctx = app
    api.state.token = token
    api.state.port = port
    api.state.exit_requested = threading.Event()

    @api.middleware("http")
    async def guard(request: Request, call_next):
        host = request.headers.get("host", "")
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return JSONResponse({"detail": "forbidden host"}, status_code=403)
        p = request.url.path
        protected = p.startswith(("/api/", "/thumbs/"))
        if protected:
            tok = request.cookies.get(COOKIE) or request.query_params.get("token") or request.headers.get("x-token")
            if tok != token:
                return JSONResponse({"detail": "unauthorized"}, status_code=401)
        resp = await call_next(request)
        if p == "/api/exit" and api.state.exit_requested.is_set():
            threading.Timer(0.5, lambda: os._exit(0)).start()
        return resp

    # ---------- 状态与设置 ----------

    @api.get("/api/state")
    def state():
        return app.state()

    @api.post("/api/settings")
    def update_settings(body: SettingsIn):
        changes = {k: v for k, v in body.model_dump().items() if v is not None}
        if "threads" in changes:
            changes["threads"] = max(0, min(64, int(changes["threads"])))
        app.settings.update(**changes)
        return {"ok": True, "settings": app.state()["settings"]}

    # ---------- 文件夹与索引 ----------

    @api.post("/api/folders")
    def add_folder(body: FolderIn):
        try:
            return {"folder": app.add_folder(body.path), "index": app.indexer.snapshot()}
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @api.post("/api/folders/pick")
    def pick_folder():
        return {"path": pick_folder_dialog()}

    @api.delete("/api/folders/{folder_id}")
    def remove_folder(folder_id: int):
        if not app.store.get_folder(folder_id):
            raise HTTPException(404, "folder not found")
        app.remove_folder(folder_id)
        return {"ok": True}

    @api.post("/api/folders/{folder_id}/rescan")
    def rescan(folder_id: int):
        if not app.store.get_folder(folder_id):
            raise HTTPException(404, "folder not found")
        app.indexer.start(folder_id)
        return {"ok": True}

    @api.post("/api/scan")
    def scan_all():
        app.indexer.start()
        return {"ok": True}

    @api.post("/api/index/pause")
    def pause():
        app.indexer.pause()
        return app.indexer.snapshot()

    @api.post("/api/index/resume")
    def resume():
        app.indexer.resume()
        return app.indexer.snapshot()

    @api.post("/api/index/retry")
    def retry():
        return {"ok": True, "count": app.retry_failed()}

    @api.post("/api/clear")
    def clear(body: ClearIn):
        if body.what == "index":
            return {"ok": True, "removed": {"images": app.clear_index()}}
        if body.what == "thumbs":
            return {"ok": True, "removed": {"thumbs": app.clear_thumbs()}}
        if body.what == "all":
            return {"ok": True, "removed": app.clear_all()}
        raise HTTPException(400, "what 必须是 index / thumbs / all")

    # ---------- 模型 ----------

    @api.post("/api/model/download")
    def model_download():
        return {"ok": app.download.start(paths.model_dir(), on_done=app._on_model_ready)}

    @api.post("/api/model/cancel")
    def model_cancel():
        app.download.cancel()
        return {"ok": True}

    @api.post("/api/model/verify")
    def model_verify():
        ok = downloader.verify(paths.model_dir())
        if ok and not app.model.loaded():
            app.model = ModelRunner(paths.model_dir(), app.settings.data.intra_op_threads)
            app.indexer.model = app.model
            app.indexer.start()
        return {"ok": ok}

    @api.post("/api/model/open-folder")
    def model_open_folder():
        d = paths.model_dir()
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(d))  # type: ignore[attr-defined]
        except OSError as e:
            raise HTTPException(500, f"无法打开：{e}") from e
        return {"ok": True}

    # ---------- 搜索与浏览 ----------

    @api.get("/api/search")
    def search(
        q: str = Query(..., min_length=1, max_length=200),
        folders: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        exts: str | None = None,
        min_w: int = 0,
        min_h: int = 0,
        name: str = "",
        strict: int = 0,
        collapse: int = 1,
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500),
    ):
        t0 = time.perf_counter()
        if not app.model.available():
            raise HTTPException(503, "模型尚未就绪")
        try:
            vec = app.model.encode_texts([q])[0]
        except Exception as e:
            log.exception("文本编码失败")
            raise HTTPException(500, f"文本编码失败：{e}") from e
        s = app.settings.data
        results, total = app.index.search(
            vec,
            folder_ids=_parse_ids(folders),
            date_from=_parse_date(date_from),
            date_to=_parse_date(date_to),
            exts=_parse_exts(exts),
            min_w=max(0, min_w),
            min_h=max(0, min_h),
            name=name,
            strict_ratio=(s.strict_ratio if strict else None),
            strict_min=s.strict_min,
            offset=offset,
            limit=limit,
            collapse=bool(collapse),
        )
        for r in results:
            r["score"] = round(r["score"], 4)
        return {"results": results, "total": total, "took_ms": round((time.perf_counter() - t0) * 1000, 1)}

    @api.get("/api/recent")
    def recent(
        offset: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=500),
        folders: str | None = None,
    ):
        results, total = app.index.recent(offset=offset, limit=limit, folder_ids=_parse_ids(folders))
        return {"results": results, "total": total}

    @api.get("/api/images/{image_id}")
    def image_detail(image_id: int):
        row = app.store.get_image(image_id)
        if not row:
            raise HTTPException(404, "image not found")
        d = dict(row)
        d.pop("emb", None)
        d["paths"] = app.store.paths_of_duplicates(image_id) or [row["path"]]
        return d

    @api.post("/api/images/{image_id}/open")
    def image_open(image_id: int):
        row = app.store.get_image(image_id)
        if not row:
            raise HTTPException(404, "image not found")
        try:
            os.startfile(row["path"])  # type: ignore[attr-defined]
        except OSError as e:
            raise HTTPException(500, f"无法打开：{e}") from e
        return {"ok": True}

    @api.post("/api/images/{image_id}/show")
    def image_show(image_id: int, body: PathIn | None = None):
        row = app.store.get_image(image_id)
        if not row:
            raise HTTPException(404, "image not found")
        path = body.path if body and body.path else row["path"]
        # 用整条命令行字符串：路径带空格时 explorer 需要的是 /select,"完整路径"
        subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
        return {"ok": True}

    @api.get("/api/file/{image_id}")
    def image_file(image_id: int):
        row = app.store.get_image(image_id)
        if not row or not Path(row["path"]).exists():
            raise HTTPException(404, "image not found")
        return FileResponse(row["path"], headers={"Cache-Control": "private, max-age=3600"})

    @api.get("/thumbs/{image_id}.jpg")
    def thumb(image_id: int):
        tp = thumb_path(image_id)
        if tp.exists():
            return FileResponse(tp, headers={"Cache-Control": "private, max-age=86400"})
        row = app.store.get_image(image_id)
        if not row or not Path(row["path"]).exists():
            raise HTTPException(404, "image not found")
        return FileResponse(row["path"], headers={"Cache-Control": "private, max-age=3600"})

    # ---------- 其它 ----------

    @api.get("/api/log/tail")
    def log_tail(n: int = 200):
        p = paths.logs_dir() / "imgsearch.log"
        if not p.exists():
            return {"lines": []}
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        return {"lines": lines[-n:]}

    @api.post("/api/exit")
    def exit_app():
        api.state.exit_requested.set()
        app.shutdown()
        return {"ok": True}

    @api.get("/api/ping")
    def ping():
        return {"ok": True, "version": __version__}

    ui = paths.ui_dir()
    if ui.exists():
        api.mount("/static", StaticFiles(directory=str(ui)), name="static")

        @api.get("/")
        def index_page():
            return FileResponse(ui / "index.html")
    else:  # pragma: no cover
        @api.get("/")
        def index_page():  # type: ignore[misc]
            return {"detail": "ui not found"}

    return api
