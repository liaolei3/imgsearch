"""用 onnxruntime 自带的动态量化把 fp32 模型压成 int8（逐通道、8 位权重），
与 Xenova 的 7 位权重版本对比精度。不需要 PyTorch。

用法：python spike/quantize_dyn.py
输出：models/chinese-clip-vit-base-patch16/onnx/model_int8_dyn.onnx
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _bootstrap import preload_vc_runtime

preload_vc_runtime()

from common import MODEL_DIR
from onnxruntime.quantization import QuantType, quantize_dynamic


def main() -> int:
    src = MODEL_DIR / "onnx" / "model.onnx"
    dst = MODEL_DIR / "onnx" / "model_int8_dyn.onnx"
    t0 = time.time()
    quantize_dynamic(
        str(src),
        str(dst),
        weight_type=QuantType.QInt8,
        per_channel=True,
        reduce_range=False,
        extra_options={"MatMulConstBOnly": True},
    )
    print(f"{dst.name}: {dst.stat().st_size / 1e6:.1f} MB, 用时 {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
