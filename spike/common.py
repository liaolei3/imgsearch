"""基准冲刺的公共工具：加载模型、预处理图片、编码文本与图片。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from _bootstrap import preload_vc_runtime

preload_vc_runtime()

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps
from tokenizers import Tokenizer

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "models" / "chinese-clip-vit-base-patch16"
OUTPUT_DIR = ROOT / "spike" / "output"
QUANTIZED = "onnx/model_quantized.onnx"
FP32 = "onnx/model.onnx"

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic"}
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
SIDE = 224
MAX_TEXT_TOKENS = 52  # Chinese-CLIP 文本塔的最大长度


def load_session(rel: str, threads: int | None = None) -> ort.InferenceSession:
    so = ort.SessionOptions()
    so.log_severity_level = 3
    if threads:
        so.intra_op_num_threads = threads
        so.inter_op_num_threads = 1
    return ort.InferenceSession(str(MODEL_DIR / rel), so, providers=["CPUExecutionProvider"])


def load_tokenizer() -> object:
    tok = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
    # tokenizers>=1.0 需要先 compile()；旧版本直接返回本身
    return tok.compile() if hasattr(tok, "compile") else tok


def load_image(path: str | Path) -> Image.Image:
    """解码图片；JPEG 用缩放解码（draft）直接得到不小于 224 的尺寸，省去全尺寸解码。"""
    with Image.open(path) as im:
        im.draft("RGB", (SIDE * 2, SIDE * 2))
        im = ImageOps.exif_transpose(im)
        return im.convert("RGB") if im.mode != "RGB" else im.copy()


def preprocess(img: Image.Image) -> np.ndarray:
    """PIL 图片 → (3, 224, 224) float32，与 ChineseCLIPFeatureExtractor 一致（不裁剪、双三次缩放）。"""
    if img.size != (SIDE, SIDE):
        img = img.resize((SIDE, SIDE), Image.Resampling.BICUBIC)
    arr = np.asarray(img, dtype=np.float32) / 255.0
    arr = (arr - MEAN) / STD
    return np.ascontiguousarray(arr.transpose(2, 0, 1))


def text_inputs(tok, texts: list[str]) -> dict[str, np.ndarray]:
    encs = [tok.encode(t) for t in texts]
    ids = [e.ids[:MAX_TEXT_TOKENS] for e in encs]
    n = max(len(x) for x in ids)
    input_ids = np.zeros((len(ids), n), dtype=np.int64)
    mask = np.zeros((len(ids), n), dtype=np.int64)
    for i, x in enumerate(ids):
        input_ids[i, : len(x)] = x
        mask[i, : len(x)] = 1
    return {"input_ids": input_ids, "attention_mask": mask}


_DUMMY_TEXT = {"input_ids": np.zeros((1, 1), dtype=np.int64), "attention_mask": np.ones((1, 1), dtype=np.int64)}
_DUMMY_PIXELS = np.zeros((1, 3, SIDE, SIDE), dtype=np.float32)


def encode_images(sess: ort.InferenceSession, batch: np.ndarray) -> np.ndarray:
    """(B, 3, 224, 224) → (B, 512) 归一化向量。文本塔喂 1 个占位 token。"""
    feeds = dict(_DUMMY_TEXT)
    feeds["pixel_values"] = batch
    return sess.run(["image_embeds"], feeds)[0].astype(np.float32)


def encode_texts(sess: ort.InferenceSession, tok, texts: list[str]) -> np.ndarray:
    """文本 → (N, 512) 归一化向量。视觉塔喂一张占位图。"""
    feeds = text_inputs(tok, texts)
    feeds["pixel_values"] = _DUMMY_PIXELS
    return sess.run(["text_embeds"], feeds)[0].astype(np.float32)
