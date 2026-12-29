"""从 ModelScope 下载模型文件（国内直连、支持断点续传与多连接、SHA256 校验）。"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MODEL_ID = "Xenova/chinese-clip-vit-base-patch16"
MODEL_PAGE = f"https://modelscope.cn/models/{MODEL_ID}"
API_FILES = "https://modelscope.cn/api/v1/models/{model}/repo/files?Revision=master&Recursive=true"
API_FILE = "https://modelscope.cn/api/v1/models/{model}/repo?Revision=master&FilePath={path}"

# 正式软件需要的文件及其固定版本的 SHA256（与 ModelScope 上的文件一致）
MODEL_FILES: dict[str, str] = {
    "onnx/model.onnx": "d4e282affd5f09e196856cc63fbd0e77c576f598fdf6f6bb78ee61f1ef7cd770",
    "tokenizer.json": "7dfbf1966ebf99d471c3796e9b457329d2b2182b817e144f1e904b957745c839",
    "tokenizer_config.json": "38fbc894183595cc1168e36150251b2fb658197b3a49f6908cce88ae22acd52a",
    "preprocessor_config.json": "61a78fdd2c7ac17b54b6190c0f4cb23423192c535003d52528d01e318a47608b",
}

ProgressFn = Callable[[int, int, float], None]  # (已下载字节, 总字节, 速度 MB/s)


class DownloadCancelled(Exception):
    pass


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while buf := f.read(chunk):
            h.update(buf)
    return h.hexdigest()


def verify(dest_root: Path) -> bool:
    """模型目录里的文件是否齐全且校验通过。"""
    return all(
        (dest_root / rel).exists() and sha256_file(dest_root / rel) == sha for rel, sha in MODEL_FILES.items()
    )


def _save_state(state_file: Path, state: dict, lock: threading.Lock) -> None:
    """尽力保存进度文件；刚写完的文件可能被杀毒软件短暂占用，重试几次仍失败就跳过（只会多下载几 MB）。"""
    with lock:
        tmp = state_file.with_suffix(".tmp")
        for attempt in range(5):
            try:
                tmp.write_text(json.dumps(state))
                tmp.replace(state_file)
                return
            except OSError:
                time.sleep(0.2 * (attempt + 1))


def _fetch_range(url: str, tmp: Path, state: dict, idx: int, start: int, end: int, chunk: int,
                 state_file: Path, lock: threading.Lock, cancel: threading.Event, retries: int = 10) -> None:
    pos = state["done"][idx]
    if pos >= end:
        return
    attempt = 0
    last_save = time.time()
    err: Exception | None = None
    while pos < end:
        if cancel.is_set():
            raise DownloadCancelled()
        try:
            req = urllib.request.Request(url, headers={"Range": f"bytes={pos}-{end - 1}"})
            with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "r+b") as f:
                if r.status != 206 and pos != start:
                    raise RuntimeError(f"服务器忽略了 Range 请求（HTTP {r.status}）")
                f.seek(pos)
                while pos < end:
                    if cancel.is_set():
                        raise DownloadCancelled()
                    buf = r.read(min(chunk, end - pos))
                    if not buf:
                        break
                    f.write(buf)
                    pos += len(buf)
                    state["done"][idx] = pos
                    if time.time() - last_save > 2:
                        _save_state(state_file, state, lock)
                        last_save = time.time()
        except DownloadCancelled:
            raise
        except (OSError, RuntimeError) as e:
            err = e
        if pos < end:
            attempt += 1
            if attempt > retries:
                raise RuntimeError(f"下载段 {idx} 重试 {retries} 次后仍失败（{pos}/{end} 字节）：{err!r}")
            time.sleep(min(2 * attempt, 10))
    _save_state(state_file, state, lock)


def download_file(url: str, dest: Path, size: int, sha: str, *, progress: ProgressFn | None = None,
                  cancel: threading.Event | None = None, connections: int = 6, chunk: int = 1 << 20) -> None:
    """下载单个文件到 dest；已存在且校验通过则跳过。"""
    cancel = cancel or threading.Event()
    if dest.exists() and dest.stat().st_size == size and sha256_file(dest) == sha:
        if progress:
            progress(size, size, 0.0)
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    state_file = dest.with_name(dest.name + ".part.json")

    n = max(1, min(connections, size // chunk or 1))
    bounds = [size * i // n for i in range(n + 1)]
    lock = threading.Lock()
    state = None
    if tmp.exists() and state_file.exists():
        try:
            state = json.loads(state_file.read_text())
        except json.JSONDecodeError:
            state = None
    if state is None or state["size"] != size or state["sha"] != sha or len(state["done"]) != n:
        with open(tmp, "wb") as f:
            f.truncate(size)
        state = {"size": size, "sha": sha, "done": [bounds[i] for i in range(n)]}
        _save_state(state_file, state, lock)

    starts = sum(bounds[i] for i in range(n))
    t0 = time.time()
    last = 0.0
    futs: list = []
    try:
        with ThreadPoolExecutor(n) as ex:
            futs = [
                ex.submit(_fetch_range, url, tmp, state, i, bounds[i], bounds[i + 1], chunk, state_file, lock, cancel)
                for i in range(n)
            ]
            while any(not f.done() for f in futs):
                time.sleep(0.25)
                now = time.time()
                if progress and now - last >= 0.5:
                    last = now
                    done = sum(state["done"]) - starts
                    progress(done, size, done / max(now - t0, 1e-6) / 1e6)
            for f in futs:
                f.result()
    except BaseException:
        for f in futs:
            f.cancel()
        raise
    got = sha256_file(tmp)
    if got != sha:
        tmp.unlink(missing_ok=True)
        state_file.unlink(missing_ok=True)
        raise RuntimeError(f"模型文件校验失败：期望 {sha}，实际 {got}")
    _replace_with_retry(tmp, dest)
    state_file.unlink(missing_ok=True)
    if progress:
        progress(size, size, 0.0)


def _replace_with_retry(src: Path, dst: Path, attempts: int = 10) -> None:
    for i in range(attempts):
        try:
            src.replace(dst)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(0.5 * (i + 1))


def download_model(dest_root: Path, *, progress: ProgressFn | None = None,
                   cancel: threading.Event | None = None) -> None:
    """下载全部模型文件到 dest_root（保持仓库内相对路径）。"""
    for rel, sha in MODEL_FILES.items():
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled()
        size = _remote_size(rel)  # 以 ModelScope 文件列表为准；失败时退化为 HEAD 探测
        url = API_FILE.format(model=MODEL_ID, path=urllib.parse.quote(rel))
        download_file(url, dest_root / rel, size, sha, progress=progress, cancel=cancel)


def _remote_size(rel: str) -> int:
    try:
        with urllib.request.urlopen(API_FILES.format(model=MODEL_ID), timeout=30) as r:
            data = json.load(r)
        for f in data["Data"]["Files"]:
            if f["Path"] == rel:
                return int(f["Size"])
    except (OSError, ValueError, KeyError):
        pass
    with urllib.request.urlopen(API_FILE.format(model=MODEL_ID, path=urllib.parse.quote(rel)), timeout=30) as r:
        return int(r.headers["Content-Length"])
