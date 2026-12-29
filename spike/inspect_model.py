"""检查 Chinese-CLIP ONNX 图：输入/输出张量名、形状、类型，并做一次前向验证。

用法：python spike/inspect_model.py [onnx/model_quantized.onnx]
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _bootstrap import preload_vc_runtime

preload_vc_runtime()

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "models" / "chinese-clip-vit-base-patch16"


def describe(session: ort.InferenceSession) -> None:
    print("== inputs ==")
    for i in session.get_inputs():
        print(f"  {i.name:20s} {i.type:10s} {i.shape}")
    print("== outputs ==")
    for o in session.get_outputs():
        print(f"  {o.name:20s} {o.type:10s} {o.shape}")


def main(rel: str) -> int:
    path = MODEL_DIR / rel
    print(f"loading {path} ({path.stat().st_size / 1e6:.1f} MB)")
    t0 = time.time()
    so = ort.SessionOptions()
    so.log_severity_level = 3
    sess = ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])
    print(f"load time {time.time() - t0:.2f}s")
    describe(sess)

    cfg = json.loads((MODEL_DIR / "preprocessor_config.json").read_text())
    print("== preprocessor_config ==")
    print(json.dumps(cfg, ensure_ascii=False, indent=1))
    raw_tok = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
    # tokenizers>=1.0 需要先 compile() 得到可编码的对象；旧版本 Tokenizer 本身就能 encode
    tok = raw_tok.compile() if hasattr(raw_tok, "compile") else raw_tok
    enc = tok.encode("一只橘猫在草地上")
    print("== tokenizer ==")
    print("ids:", enc.ids, "attention:", enc.attention_mask)

    names = [i.name for i in sess.get_inputs()]
    feeds: dict[str, np.ndarray] = {}
    for n in names:
        if "pixel" in n:
            feeds[n] = np.random.rand(1, 3, 224, 224).astype(np.float32)
        elif "mask" in n:
            feeds[n] = np.ones((1, len(enc.ids)), dtype=np.int64)
        elif "position" in n:
            feeds[n] = np.arange(len(enc.ids), dtype=np.int64)[None, :]
        else:
            feeds[n] = np.array([enc.ids], dtype=np.int64)
    t0 = time.time()
    outs = sess.run(None, feeds)
    print(f"forward time {time.time() - t0:.3f}s")
    for o, v in zip(sess.get_outputs(), outs, strict=True):
        arr = np.asarray(v)
        print(f"  {o.name:20s} shape={arr.shape} dtype={arr.dtype} norm={np.linalg.norm(arr):.4f}")
        if arr.size <= 4:
            print("    value:", arr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "onnx/model_quantized.onnx"))
