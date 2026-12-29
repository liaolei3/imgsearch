"""后台索引器：扫描文件夹、处理新增/变化的图片、生成向量与缩略图、合并重复文件。

运行在一个守护线程里；状态通过 `snapshot()` 给界面轮询；可暂停/继续；重启后自动续做未完成的记录。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from .config import SettingsStore
from .model import (
    ModelRunner,
    date_taken,
    iter_image_files,
    load_image,
    make_thumb,
    preprocess,
    sha256_file,
)
from .store import Store, path_key, thumb_path

log = logging.getLogger(__name__)

SCAN_BATCH = 500          # 扫描时每处理多少个文件写一次库
DECODE_THREADS = 4
PENDING_FETCH = 128
ENCODE_BATCH = 32


class Indexer:
    def __init__(self, store: Store, model: ModelRunner, settings: SettingsStore,
                 on_change: Callable[[], None] | None = None) -> None:
        self.store = store
        self.model = model
        self.settings = settings
        self.on_change = on_change
        self._wake = threading.Event()
        self._pause = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._scan_requested: list[int | None] = []  # None = 全部文件夹
        self._thread: threading.Thread | None = None
        self._state: dict = {}
        self._t0 = 0.0
        self._pending0 = 0
        self._last_change = 0.0
        self.cycles = 0  # 完成的扫描/索引轮数（测试与状态用）
        self._reset_counters()

    # ---------- 对外接口 ----------

    def start(self, folder_id: int | None = None) -> None:
        """请求扫描（None = 全部）；线程未启动则启动。"""
        with self._lock:
            self._scan_requested.append(folder_id)
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="imgsearch-indexer", daemon=True)
            self._thread.start()
        self._wake.set()

    def pause(self) -> None:
        self._pause.set()

    def resume(self) -> None:
        self._pause.clear()
        self._wake.set()

    def paused(self) -> bool:
        return self._pause.is_set()

    def stop(self) -> None:
        self._stop.set()
        self._pause.clear()
        self._wake.set()

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._state)

    # ---------- 内部 ----------

    def _reset_counters(self) -> None:
        self._state = {
            "running": False, "paused": self._pause.is_set(), "phase": "idle", "folder_id": None,
            "found": 0, "pending": self.store.count_pending(), "done": 0, "failed": 0,
            "rate": 0.0, "eta_seconds": None, "started_at": None, "message": "",
        }

    def _update(self, **kw) -> None:
        with self._lock:
            self._state.update(kw)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait()
            self._wake.clear()
            if self._stop.is_set():
                break
            try:
                self._run()
            except Exception as e:
                log.exception("索引线程出错")
                self._update(message=f"索引出错：{e}")
        self._update(running=False, phase="idle")

    def _run(self) -> None:
        with self._lock:
            targets = self._scan_requested
            self._scan_requested = []
        self._t0 = time.time()
        self._pending0 = 0
        self._reset_counters()
        self._update(running=True, started_at=self._t0)
        try:
            if targets:
                self._update(phase="scanning")
                ids = None if None in targets else sorted({t for t in targets if t is not None})
                self._scan_folders(ids)
            pending = self.store.count_pending()
            if pending:
                self._pending0 = pending
                self._update(phase="indexing", pending=pending)
                self._process_pending()
        finally:
            self._reset_counters()
            self._update(paused=self._pause.is_set())
            self.cycles += 1
        if self.on_change:
            self.on_change()

    # ---------- 扫描 ----------

    def _scan_folders(self, folder_ids: list[int] | None) -> None:
        folders = self.store.list_folders()
        for f in folders:
            if folder_ids is not None and f["id"] not in folder_ids:
                continue
            if self._stop.is_set():
                return
            self._update(folder_id=f["id"], message=f["path"])
            root = Path(f["path"])
            if not root.is_dir():
                self.store.set_folder_scanned(f["id"], unavailable=True)
                continue
            try:
                self._scan_one(f["id"], root)
            except OSError as e:
                log.warning("扫描 %s 失败: %s", root, e)
            self.store.set_folder_scanned(f["id"], unavailable=False)
            self._notify()

    def _scan_one(self, folder_id: int, root: Path) -> None:
        known = {
            r["path_key"]: r
            for r in self._rows_for_folder(folder_id)
        }
        excluded = set(self.settings.data.excluded_dirs)
        seen: list[int] = []
        found = 0
        for entry in iter_image_files(root, excluded):
            if self._stop.is_set():
                return
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            found += 1
            key = path_key(entry.path)
            row = known.get(key)
            if row is not None and row["size"] == st.st_size and abs(row["mtime"] - st.st_mtime) < 1e-6:
                image_id = row["id"]
            else:
                image_id = self.store.upsert_pending(
                    folder_id, entry.path, st.st_size, st.st_mtime, os.path.splitext(entry.name)[1].lower()
                )
            seen.append(image_id)
            if len(seen) % SCAN_BATCH == 0:
                self._update(found=found, pending=self.store.count_pending())
                self._wait_if_paused()
        orphans = self.store.forget_missing(folder_id, seen)
        for oid in orphans:
            _remove_thumb(oid)
        self._update(found=found, pending=self.store.count_pending())

    def _rows_for_folder(self, folder_id: int) -> list:
        with self.store.lock:
            return self.store.conn.execute(
                "SELECT i.id, i.path_key, i.size, i.mtime FROM images i "
                "JOIN image_folders l ON l.image_id=i.id WHERE l.folder_id=?",
                (folder_id,),
            ).fetchall()

    # ---------- 处理待索引图片 ----------

    def _process_pending(self) -> None:
        done = failed = 0
        while not self._stop.is_set():
            self._wait_if_paused()
            rows = self.store.pending_batch(PENDING_FETCH)
            if not rows:
                break
            results = self._prepare(rows)
            to_encode: list[tuple[int, object]] = []
            batch_primary: dict[str, tuple[int, float]] = {}  # 同一批里的主记录：sha → (id, mtime)
            for r, prep in zip(rows, results, strict=True):
                if prep is None:
                    self.store.set_failed(r["id"], "无法读取图片")
                    failed += 1
                    continue
                sha = prep["sha256"]
                primary = self.store.find_duplicate(sha, exclude_id=r["id"])
                if primary is not None:
                    self.store.set_duplicate(r["id"], primary, sha)
                    _remove_thumb(r["id"])
                    done += 1
                    continue
                prev = batch_primary.get(sha)
                if prev is None:
                    batch_primary[sha] = (r["id"], r["mtime"])
                    to_encode.append((r["id"], prep))
                elif r["mtime"] < prev[1]:
                    # 当前这条更老（是原件）：它当主记录，刚才那条改为副本
                    self.store.set_duplicate(prev[0], r["id"], sha)
                    _remove_thumb(prev[0])
                    to_encode = [(i, p) for i, p in to_encode if i != prev[0]]
                    batch_primary[sha] = (r["id"], r["mtime"])
                    to_encode.append((r["id"], prep))
                else:
                    self.store.set_duplicate(r["id"], prev[0], sha)
                    _remove_thumb(r["id"])
                    done += 1
            for i in range(0, len(to_encode), ENCODE_BATCH):
                self._wait_if_paused()
                if self._stop.is_set():
                    return
                chunk = to_encode[i : i + ENCODE_BATCH]
                self._encode_and_save(chunk)
                done += len(chunk)
                self._progress(done, failed)
            self._progress(done, failed)
            self._notify()

    def _prepare(self, rows) -> list:
        """并行解码、取元数据、算指纹、写缩略图。失败返回 None。"""

        def one(r):
            try:
                img = load_image(r["path"])
                prep = preprocess(img)
                has_thumb = make_thumb(img, thumb_path(r["id"]))
                return {"arr": prep, "sha256": sha256_file(r["path"]), "width": img.width, "height": img.height,
                        "date": date_taken(img), "has_thumb": has_thumb}
            except Exception as e:  # noqa: BLE001
                log.debug("读取失败 %s: %s", r["path"], e)
                return None

        with ThreadPoolExecutor(DECODE_THREADS) as ex:
            return list(ex.map(one, rows))

    def _encode_and_save(self, chunk: list[tuple[int, dict]]) -> None:
        batch = np.stack([c[1]["arr"] for c in chunk])
        emb = self.model.encode_images(batch)
        for (image_id, prep), v in zip(chunk, emb, strict=True):
            self.store.set_done(
                image_id, v, width=prep["width"], height=prep["height"], date_taken=prep["date"],
                sha256=prep["sha256"], has_thumb=prep["has_thumb"],
            )

    # ---------- 杂项 ----------

    def _wait_if_paused(self) -> None:
        if self._pause.is_set():
            self._update(paused=True, phase="paused")
            while self._pause.is_set() and not self._stop.is_set():
                time.sleep(0.2)
            self._update(paused=False, phase="indexing")

    def _progress(self, done: int, failed: int) -> None:
        elapsed = max(time.time() - self._t0, 1e-6)
        rate = done / elapsed
        remaining = max(self._pending0 - done - failed, 0)
        self._update(done=done, failed=failed, pending=self.store.count_pending(), rate=rate,
                     eta_seconds=remaining / rate if rate > 0 else None)

    def _notify(self) -> None:
        """有新向量可搜时通知搜索层刷新（最多每秒一次，由搜索层自行节流）。"""
        if self.on_change:
            self.on_change()


def _remove_thumb(image_id: int) -> None:
    try:
        thumb_path(image_id).unlink(missing_ok=True)
    except OSError:
        pass
