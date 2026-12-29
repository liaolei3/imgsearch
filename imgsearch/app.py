"""应用上下文：把存储、模型、索引器、搜索层和模型下载串起来。"""

from __future__ import annotations

import logging
import shutil
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

from . import __version__, downloader, paths
from .config import SettingsStore
from .indexer import Indexer
from .model import ModelRunner
from .search import SearchIndex
from .store import Store

log = logging.getLogger(__name__)


class ModelDownload:
    """模型下载状态（界面轮询）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.state: dict[str, Any] = {"status": "idle", "file": None, "downloaded": 0, "total": 0,
                                      "speed": 0.0, "error": None}
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._t0 = 0.0

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self.state)

    def _set(self, **kw: Any) -> None:
        with self._lock:
            self.state.update(kw)

    def start(self, model_dir: Path, on_done) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return False
        self._cancel.clear()
        self._t0 = time.time()
        self._set(status="downloading", error=None, downloaded=0, total=0, speed=0.0)

        def run() -> None:
            try:
                for rel in downloader.MODEL_FILES:
                    self._set(file=rel)
                    size = downloader._remote_size(rel)
                    url = downloader.API_FILE.format(model=downloader.MODEL_ID, path=urllib.parse.quote(rel))
                    downloader.download_file(
                        url, model_dir / rel, size, downloader.MODEL_FILES[rel],
                        progress=self._progress, cancel=self._cancel,
                    )
                if not downloader.verify(model_dir):
                    raise RuntimeError("下载后校验失败")
                with self._lock:
                    total = self.state["total"]
                self._set(status="done", downloaded=total, total=total, file=None)
                log.info("模型下载完成，用时 %.0fs", time.time() - self._t0)
                on_done()
            except downloader.DownloadCancelled:
                self._set(status="idle", file=None)
            except Exception as e:
                log.exception("模型下载失败")
                self._set(status="error", error=str(e)[:300], file=None)

        self._thread = threading.Thread(target=run, name="imgsearch-download", daemon=True)
        self._thread.start()
        return True

    def cancel(self) -> None:
        self._cancel.set()

    def _progress(self, done: int, total: int, speed: float) -> None:
        self._set(downloaded=done, total=total, speed=speed)


class App:
    def __init__(self, data_dir: Path | None = None) -> None:
        if data_dir:
            import os

            os.environ["IMGSEARCH_DATA_DIR"] = str(data_dir)
        paths.ensure_dirs()
        self.settings = SettingsStore()
        self.store = Store()
        self.model = ModelRunner(paths.model_dir(), self.settings.data.intra_op_threads)
        self.index = SearchIndex(self.store)
        self.download = ModelDownload()
        self.indexer = Indexer(self.store, self.model, self.settings, on_change=self.index.mark_dirty)
        self.started_at = time.time()

    # ---------- 启动 / 关闭 ----------

    def start(self) -> None:
        if self.model.available():
            if not downloader.verify(paths.model_dir()):
                log.warning("模型文件校验失败，重新下载")
                shutil.rmtree(paths.model_dir(), ignore_errors=True)
            else:
                threading.Thread(target=self._warmup, name="imgsearch-warmup", daemon=True).start()
                self.indexer.start()  # 续做上次未完成的记录
                return
        self.download.start(paths.model_dir(), on_done=self._on_model_ready)

    def _warmup(self) -> None:
        """提前加载模型，让第一次搜索不必等模型加载。"""
        try:
            self.model.ensure_loaded()
            self.index.refresh_if_dirty()
        except Exception as e:  # noqa: BLE001
            log.warning("模型预热失败：%s", e)

    def _on_model_ready(self) -> None:
        self.model = ModelRunner(paths.model_dir(), self.settings.data.intra_op_threads)
        self.indexer.model = self.model
        threading.Thread(target=self._warmup, daemon=True).start()
        self.indexer.start()

    def shutdown(self) -> None:
        self.indexer.stop()
        self.download.cancel()
        try:
            self.store.close()
        except Exception as e:  # noqa: BLE001
            log.debug("关闭存储失败：%s", e)

    # ---------- 文件夹 ----------

    def add_folder(self, path: str) -> dict:
        from .store import normalize_folder

        p = normalize_folder(path)
        if not Path(p).is_dir():
            raise ValueError(f"文件夹不存在：{p}")
        folder = self.store.add_folder(p)
        self.indexer.start(folder["id"])
        return dict(folder)

    def remove_folder(self, folder_id: int) -> None:
        orphans = self.store.remove_folder(folder_id)
        from .store import thumb_path

        for oid in orphans:
            thumb_path(oid).unlink(missing_ok=True)
        self.index.mark_dirty()

    def retry_failed(self) -> int:
        with self.store.lock, self.store.conn:
            cur = self.store.conn.execute("UPDATE images SET status=0 WHERE status=2")
        self.indexer.start()
        return int(cur.rowcount or 0)

    # ---------- 清理 ----------

    def clear_index(self) -> int:
        self.indexer.stop()
        time.sleep(0.3)
        ids = self.store.clear_index()
        self._delete_thumbs(ids)
        self.index.mark_dirty()
        return len(ids)

    def clear_thumbs(self) -> int:
        count = 0
        if paths.thumbs_dir().exists():
            for p in paths.thumbs_dir().rglob("*.jpg"):
                p.unlink(missing_ok=True)
                count += 1
        with self.store.lock, self.store.conn:
            self.store.conn.execute("UPDATE images SET has_thumb=0")
        return count

    def clear_all(self) -> dict:
        n_index = self.clear_index()
        n_thumbs = self.clear_thumbs()
        for p in paths.logs_dir().glob("*.log"):
            p.unlink(missing_ok=True)
        self.settings.data = type(self.settings.data)()
        self.settings.save()
        return {"index": n_index, "thumbs": n_thumbs}

    @staticmethod
    def _delete_thumbs(ids: list[int]) -> None:
        from .store import thumb_path

        for i in ids:
            thumb_path(i).unlink(missing_ok=True)

    # ---------- 状态 ----------

    def state(self) -> dict:
        dl = self.download.snapshot()
        model_dir = paths.model_dir()
        details = []
        for rel in downloader.MODEL_FILES:
            p = model_dir / rel
            details.append({"path": rel, "size": p.stat().st_size if p.exists() else 0})
        return {
            "version": __version__,
            "folders": self.store.list_folders(),
            "counts": self.store.counts(),
            "index": self.indexer.snapshot(),
            "model": {
                "available": self.model.available(), "loaded": self.model.loaded(),
                "load_seconds": self.model.load_seconds, "download": dl,
                "page": downloader.MODEL_PAGE, "files": list(downloader.MODEL_FILES),
                "name": "Chinese-CLIP ViT-B/16", "dir": str(model_dir),
                "details": details, "total_bytes": sum(d["size"] for d in details),
            },
            "settings": {
                "threads": self.settings.data.threads, "strict_ratio": self.settings.data.strict_ratio,
                "strict_min": self.settings.data.strict_min, "open_browser_on_start": self.settings.data.open_browser_on_start,
            },
            "data_dir": str(paths.data_dir()),
            "started_at": self.started_at,
        }
