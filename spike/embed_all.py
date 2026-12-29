"""对测试集全部图片用指定模型计算向量，保存 spike/output/emb_<文件名>.npy，并报告吞吐。

用法：python spike/embed_all.py onnx/model_uint8.onnx
"""

from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import numpy as np
from common import (
    OUTPUT_DIR,
    encode_images,
    load_image,
    load_session,
    preprocess,
)

BATCH = 32
THREADS = 14


def embed_all(rel: str, manifest: list[dict]) -> tuple[np.ndarray, list[dict], float]:
    sess = load_session(rel, THREADS)
    used: list[dict] = []
    out: list[np.ndarray] = []
    t0 = time.perf_counter()

    def decode(p: str):
        try:
            return preprocess(load_image(p))
        except Exception:  # noqa: BLE001
            return None

    with ThreadPoolExecutor(4) as ex:
        for i in range(0, len(manifest), BATCH):
            chunk = manifest[i : i + BATCH]
            arrs = list(ex.map(decode, [m["path"] for m in chunk]))
            keep = [(m, a) for m, a in zip(chunk, arrs, strict=True) if a is not None]
            if keep:
                out.append(encode_images(sess, np.stack([a for _, a in keep])))
                used.extend(m for m, _ in keep)
    elapsed = time.perf_counter() - t0
    return np.vstack(out), used, len(used) / elapsed


def main(rel: str) -> int:
    manifest = json.loads((OUTPUT_DIR / "manifest.json").read_text(encoding="utf-8"))
    emb, used, thr = embed_all(rel, manifest)
    stem = Path(rel).stem
    np.save(OUTPUT_DIR / f"emb_{stem}.npy", emb)
    (OUTPUT_DIR / f"used_{stem}.json").write_text(json.dumps(used, ensure_ascii=False), encoding="utf-8")
    print(f"{rel}: {len(used)} 张, {thr:.1f} 张/秒 → 1 万张 {10000 / thr / 60:.1f} 分钟")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
