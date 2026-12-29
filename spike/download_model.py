"""从 ModelScope 下载 Chinese-CLIP ONNX 模型文件。

特性：多连接分段下载、断点续传（.part.json 记录每段的进度）、SHA256 校验。
软件首次启动下载模型时复用同一套逻辑。

用法：
    python spike/download_model.py                      # 下载基准冲刺需要的全部文件
    python spike/download_model.py --files onnx/model_quantized.onnx
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DEFAULT_MODEL = "Xenova/chinese-clip-vit-base-patch16"
API_FILES = "https://modelscope.cn/api/v1/models/{model}/repo/files?Revision=master&Recursive=true"
API_FILE = "https://modelscope.cn/api/v1/models/{model}/repo?Revision=master&FilePath={path}"

# 基准冲刺需要：量化版 + fp32 原版（对照） + 分词器/预处理配置
SPIKE_FILES = [
    "onnx/model_quantized.onnx",
    "onnx/model.onnx",
    "tokenizer.json",
    "tokenizer_config.json",
    "preprocessor_config.json",
    "config.json",
    "vocab.txt",
]
# 正式软件只需要这些（基准冲刺结论：int8 量化未通过 97% 召回门槛，采用 fp32 原版）
APP_FILES = [
    "onnx/model.onnx",
    "tokenizer.json",
    "tokenizer_config.json",
    "preprocessor_config.json",
]


def list_files(model: str) -> dict[str, dict]:
    """返回 {path: {"Size": int, "Sha256": str}}。"""
    with urllib.request.urlopen(API_FILES.format(model=model), timeout=30) as r:
        data = json.load(r)
    return {f["Path"]: f for f in data["Data"]["Files"]}


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while buf := f.read(chunk):
            h.update(buf)
    return h.hexdigest()


def _save_state(state_file: Path, state: dict, lock: threading.Lock) -> None:
    with lock:
        tmp = state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        tmp.replace(state_file)


def _fetch_range(
    url: str,
    tmp: Path,
    state: dict,
    idx: int,
    start: int,
    end: int,
    chunk: int,
    state_file: Path,
    lock: threading.Lock,
    retries: int = 10,
) -> None:
    """下载 [start, end) 这一段到 tmp 的对应位置；断线或提前结束时从断点重试。"""
    pos = state["done"][idx]
    if pos >= end:
        return
    attempt = 0
    last_save = time.time()
    err: Exception | None = None
    while pos < end:
        try:
            req = urllib.request.Request(url, headers={"Range": f"bytes={pos}-{end - 1}"})
            with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "r+b") as f:
                if r.status != 206 and pos != start:
                    raise RuntimeError(f"服务器忽略了 Range 请求（HTTP {r.status}）")
                f.seek(pos)
                while pos < end:
                    buf = r.read(min(chunk, end - pos))
                    if not buf:
                        break
                    f.write(buf)
                    pos += len(buf)
                    state["done"][idx] = pos
                    if time.time() - last_save > 2:
                        _save_state(state_file, state, lock)
                        last_save = time.time()
        except (OSError, RuntimeError) as e:  # 网络抖动：稍后从断点重试
            err = e
        if pos < end:
            attempt += 1
            if attempt > retries:
                raise RuntimeError(f"段 {idx} 重试 {retries} 次后仍失败于 {pos}/{end}: {err!r}")
            time.sleep(min(2 * attempt, 10))
    _save_state(state_file, state, lock)


def download(
    model: str,
    path: str,
    dest: Path,
    info: dict | None = None,
    connections: int = 4,
    chunk: int = 1 << 20,
) -> None:
    """下载一个文件到 dest；已存在且校验通过则跳过。"""
    if info is None:
        info = list_files(model)[path]
    size, sha = int(info["Size"]), info["Sha256"]
    if dest.exists() and dest.stat().st_size == size and sha256_file(dest) == sha:
        print(f"[skip] {path} 已存在且校验通过")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    state_file = dest.with_name(dest.name + ".part.json")

    n = max(1, min(connections, size // chunk or 1))
    bounds = [size * i // n for i in range(n + 1)]
    state = None
    if tmp.exists() and state_file.exists():
        try:
            state = json.loads(state_file.read_text())
        except json.JSONDecodeError:
            state = None
    lock = threading.Lock()
    if state is None or state["size"] != size or state["sha"] != sha or len(state["done"]) != n:
        with open(tmp, "wb") as f:
            f.truncate(size)
        state = {"size": size, "sha": sha, "done": [bounds[i] for i in range(n)]}
        _save_state(state_file, state, lock)

    url = API_FILE.format(model=model, path=urllib.parse.quote(path))
    starts = sum(bounds[i] for i in range(n))
    t0 = time.time()
    last_print = 0.0
    with ThreadPoolExecutor(n) as ex:
        futs = [
            ex.submit(_fetch_range, url, tmp, state, i, bounds[i], bounds[i + 1], chunk, state_file, lock)
            for i in range(n)
        ]
        while any(not f.done() for f in futs):
            time.sleep(0.5)
            now = time.time()
            if now - last_print < 1.0:
                continue
            last_print = now
            done = sum(state["done"]) - starts
            speed = done / max(now - t0, 1e-6) / 1e6
            print(f"\r{path}: {done / 1e6:7.1f}/{size / 1e6:.1f} MB  {speed:5.1f} MB/s", end="", flush=True)
        for f in futs:
            f.result()
    print()

    got = sha256_file(tmp)
    if got != sha:
        raise RuntimeError(f"SHA256 不匹配：{path} 期望 {sha} 实际 {got}")
    tmp.replace(dest)
    state_file.unlink(missing_ok=True)
    print(f"[ok] {path}  {size / 1e6:.1f} MB  用时 {time.time() - t0:.0f}s")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--dest", default=None, help="默认 models/<模型名>")
    ap.add_argument("--files", nargs="*", default=None, help="默认下载基准冲刺所需文件")
    ap.add_argument("--app-only", action="store_true", help="只下载正式软件需要的文件")
    ap.add_argument("--connections", type=int, default=4)
    a = ap.parse_args(argv)

    dest_root = Path(a.dest) if a.dest else Path("models") / a.model.split("/")[-1]
    files = APP_FILES if a.app_only else (a.files or SPIKE_FILES)
    listing = list_files(a.model)
    for path in files:
        if path not in listing:
            print(f"[missing] {a.model} 里没有 {path}", file=sys.stderr)
            return 1
        download(a.model, path, dest_root / path, listing[path], a.connections)
    return 0


if __name__ == "__main__":
    sys.exit(main())
