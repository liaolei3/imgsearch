"""速度基准：解码/预处理耗时、推理耗时（批大小 × 线程数）、文本编码耗时，量化版 vs fp32，
并模拟真实索引流程（解码线程 + 推理）测端到端吞吐。

用法：python spike/bench_speed.py
输出：spike/output/speed.json
"""

from __future__ import annotations

import json
import queue
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import (
    FP32,
    OUTPUT_DIR,
    QUANTIZED,
    encode_images,
    encode_texts,
    load_image,
    load_session,
    load_tokenizer,
    preprocess,
)

N_DECODE = 200
N_PIPELINE = 512
THREADS = [8, 14, 20, 28]
BATCHES = [1, 8, 16, 32, 64]
QUERIES = ["一只橘猫在草地上", "汽车", "报错弹窗截图", "一张图表", "风景照片", "美食", "人物肖像", "卡通表情包"]


def measure(fn, min_seconds: float = 1.0, max_runs: int = 50) -> tuple[float, int]:
    """重复运行 fn 直到累计超过 min_seconds；返回 (总秒数, 运行次数)。"""
    fn()  # 预热
    runs = 0
    total = 0.0
    while total < min_seconds and runs < max_runs:
        t0 = time.perf_counter()
        fn()
        total += time.perf_counter() - t0
        runs += 1
    return total, runs


def decode_all(paths: list[str]) -> tuple[list, list[str], list[str]]:
    arrs, ok, bad = [], [], []
    for p in paths:
        try:
            arrs.append(preprocess(load_image(p)))
            ok.append(p)
        except Exception:  # noqa: BLE001
            bad.append(p)
    return arrs, ok, bad


def pipeline(sess, tok, paths: list[str], batch: int, decode_threads: int) -> float:
    """解码线程池 + 推理 主线程，返回吞吐（张/秒）。"""
    q: queue.Queue = queue.Queue(maxsize=batch * 4)
    stop = object()

    def producer(chunk: list[str]) -> None:
        for p in chunk:
            try:
                q.put(preprocess(load_image(p)))
            except Exception:  # noqa: BLE001, S110
                pass
        q.put(stop)

    chunks = [paths[i::decode_threads] for i in range(decode_threads)]
    t0 = time.perf_counter()
    threads = [threading.Thread(target=producer, args=(c,), daemon=True) for c in chunks]
    for t in threads:
        t.start()
    done = 0
    buf: list = []
    finished = 0
    while finished < len(threads):
        item = q.get()
        if item is stop:
            finished += 1
            continue
        buf.append(item)
        if len(buf) == batch:
            encode_images(sess, np_stack(buf))
            done += len(buf)
            buf.clear()
    if buf:
        encode_images(sess, np_stack(buf))
        done += len(buf)
    return done / (time.perf_counter() - t0)


def np_stack(buf: list):
    import numpy as np

    return np.stack(buf)


def main() -> int:
    import numpy as np

    manifest = json.loads((OUTPUT_DIR / "manifest.json").read_text(encoding="utf-8"))
    rng = random.Random(0)
    sample = [m["path"] for m in rng.sample(manifest, min(N_DECODE + N_PIPELINE, len(manifest)))]
    dec_paths, pipe_paths = sample[:N_DECODE], sample[N_DECODE:]
    results: dict = {"n_images": len(manifest), "decode": {}, "inference": {}, "text": {}, "pipeline": {}}

    # 1. 解码 + 预处理
    t0 = time.perf_counter()
    arrs, ok, bad = decode_all(dec_paths)
    t_seq = time.perf_counter() - t0
    results["decode"] = {
        "n": len(ok),
        "failed": len(bad),
        "sequential_ms_per_image": t_seq / max(len(ok), 1) * 1000,
    }
    for workers in (2, 4, 6):
        t0 = time.perf_counter()
        with ThreadPoolExecutor(workers) as ex:
            list(ex.map(lambda p: _safe(p), ok))
        results["decode"][f"threads{workers}_ms_per_image"] = (time.perf_counter() - t0) / len(ok) * 1000
    print("decode:", json.dumps(results["decode"], indent=1))

    # 2. 推理：批大小 × 线程数
    tok = load_tokenizer()
    for model in (QUANTIZED, FP32):
        name = Path(model).stem
        results["inference"][name] = {}
        for threads in THREADS:
            sess = load_session(model, threads)
            row = {}
            for bs in BATCHES:
                batch = np.stack([arrs[i % len(arrs)] for i in range(bs)])
                total, runs = measure(lambda sess=sess, batch=batch: encode_images(sess, batch))
                row[f"batch{bs}_ms_per_image"] = total / runs / bs * 1000
            results["inference"][name][f"threads{threads}"] = row
            print(f"{name:16s} threads={threads:2d}  " + "  ".join(f"b{bs}={row[f'batch{bs}_ms_per_image']:6.1f}ms" for bs in BATCHES))

        # 3. 文本编码（单条查询）
        sess = load_session(model, 14)
        total, runs = measure(lambda sess=sess: encode_texts(sess, tok, QUERIES[:1]))
        results["text"][name] = {"single_query_ms": total / runs * 1000}
        print(f"{name:16s} text single query {total / runs * 1000:.1f} ms")

    # 4. 端到端流水线（线程 14，批 32）
    for model in (QUANTIZED, FP32):
        name = Path(model).stem
        sess = load_session(model, 14)
        thr = pipeline(sess, tok, pipe_paths, batch=32, decode_threads=4)
        results["pipeline"][name] = {"images_per_second": thr, "threads": 14, "batch": 32, "decode_threads": 4}
        print(f"{name:16s} pipeline {thr:.1f} 张/秒 → 1 万张 {10000 / thr / 60:.1f} 分钟")

    (OUTPUT_DIR / "speed.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    print("saved", OUTPUT_DIR / "speed.json")
    return 0


def _safe(p: str):
    try:
        return preprocess(load_image(p))
    except Exception:  # noqa: BLE001
        return None


if __name__ == "__main__":
    sys.exit(main())
