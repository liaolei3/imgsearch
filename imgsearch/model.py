"""Chinese-CLIP 推理封装：加载 ONNX 模型、预处理图片、编码图片与文本。

模型文件来自 ModelScope `Xenova/chinese-clip-vit-base-patch16`（fp32，Apache-2.0），
首次启动由 downloader 下载到数据目录。图是文本塔 + 视觉塔合一的单文件，
取图片向量时文本塔喂 1 个占位 token，取文本向量时视觉塔喂一张占位图。
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from collections.abc import Iterator
from pathlib import Path

from . import vc_runtime

vc_runtime.preload_vc_runtime()

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()

log = logging.getLogger(__name__)

EMB_DIM = 512
SIDE = 224
MAX_TEXT_TOKENS = 52
THUMB_EDGE = 256
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
_DUMMY_TEXT = {"input_ids": np.zeros((1, 1), dtype=np.int64), "attention_mask": np.ones((1, 1), dtype=np.int64)}
_DUMMY_PIXELS = np.zeros((1, 3, SIDE, SIDE), dtype=np.float32)


class ModelNotReady(RuntimeError):
    pass


def preprocess(img: Image.Image) -> np.ndarray:
    """PIL 图片 → (3, 224, 224) float32，与 ChineseCLIPFeatureExtractor 一致（不裁剪、双三次缩放）。"""
    if img.mode != "RGB":
        img = img.convert("RGB")
    if img.size != (SIDE, SIDE):
        img = img.resize((SIDE, SIDE), Image.Resampling.BICUBIC)
    arr = np.asarray(img, dtype=np.float32) / 255.0
    arr = (arr - MEAN) / STD
    return np.ascontiguousarray(arr.transpose(2, 0, 1))


def load_image(path: str | Path) -> Image.Image:
    """解码图片：JPEG 用缩放解码；按 EXIF 方向摆正；HEIC 由 pillow-heif 解码；多帧/多页取第一帧。"""
    with Image.open(path) as im:
        try:
            im.draft("RGB", (SIDE * 2, SIDE * 2))
        except (ValueError, OSError):
            pass
        im = ImageOps.exif_transpose(im)
        return im.convert("RGB")


def date_taken(img: Image.Image) -> float | None:
    """EXIF 拍摄时间 → Unix 时间戳；没有则返回 None。"""
    try:
        raw = img.getexif().get(0x9003) or img.getexif().get(0x9004)  # DateTimeOriginal / DateTime
        if not raw:
            return None
        import datetime as dt

        return dt.datetime.strptime(str(raw).strip(), "%Y:%m:%d %H:%M:%S").timestamp()
    except (ValueError, TypeError, KeyError):
        return None


def make_thumb(img: Image.Image, out: Path) -> bool:
    """生成长边 256 px 的 JPEG 缩略图。"""
    try:
        t = img.copy()
        t.thumbnail((THUMB_EDGE, THUMB_EDGE), Image.Resampling.LANCZOS)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        t.convert("RGB").save(tmp, "JPEG", quality=85, optimize=True)
        tmp.replace(out)
        return True
    except OSError as e:
        log.warning("缩略图失败 %s: %s", out, e)
        return False


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while buf := f.read(1 << 20):
            h.update(buf)
    return h.hexdigest()


class ModelRunner:
    """线程安全的模型封装；模型在首次使用时加载。"""

    def __init__(self, model_dir: Path, threads: int) -> None:
        self.model_dir = Path(model_dir)
        self.threads = max(1, threads)
        self._sess: ort.InferenceSession | None = None
        self._tok = None
        self._lock = threading.Lock()
        self.load_seconds: float | None = None
        self.last_error: str | None = None

    @property
    def model_file(self) -> Path:
        return self.model_dir / "onnx" / "model.onnx"

    def available(self) -> bool:
        return self.model_file.exists() and (self.model_dir / "tokenizer.json").exists()

    def loaded(self) -> bool:
        return self._sess is not None

    def ensure_loaded(self) -> None:
        if self._sess is not None:
            return
        with self._lock:
            if self._sess is not None:
                return
            if not self.available():
                raise ModelNotReady("模型文件尚未下载")
            t0 = time.time()
            so = ort.SessionOptions()
            so.log_severity_level = 3
            so.intra_op_num_threads = self.threads
            so.inter_op_num_threads = 1
            self._sess = ort.InferenceSession(str(self.model_file), so, providers=["CPUExecutionProvider"])
            from tokenizers import Tokenizer

            tok = Tokenizer.from_file(str(self.model_dir / "tokenizer.json"))
            # tokenizers>=1.0 需要先 compile()；旧版本 Tokenizer 本身就能 encode
            self._tok = tok.compile() if hasattr(tok, "compile") else tok
            self.load_seconds = time.time() - t0
            log.info("模型加载完成 %.1fs（%d 线程）", self.load_seconds, self.threads)

    def encode_images(self, batch: np.ndarray) -> np.ndarray:
        """(B, 3, 224, 224) → (B, 512) 归一化向量。"""
        self.ensure_loaded()
        assert self._sess is not None
        feeds = dict(_DUMMY_TEXT)
        feeds["pixel_values"] = np.ascontiguousarray(batch, dtype=np.float32)
        with self._lock:
            out = self._sess.run(["image_embeds"], feeds)[0]
        return np.asarray(out, dtype=np.float32)

    def encode_texts(self, texts: list[str]) -> np.ndarray:
        """文本 → (N, 512) 归一化向量。"""
        self.ensure_loaded()
        assert self._sess is not None and self._tok is not None
        ids = [self._tok.encode(t).ids[:MAX_TEXT_TOKENS] for t in texts]
        n = max(len(x) for x in ids)
        input_ids = np.zeros((len(ids), n), dtype=np.int64)
        mask = np.zeros((len(ids), n), dtype=np.int64)
        for i, x in enumerate(ids):
            input_ids[i, : len(x)] = x
            mask[i, : len(x)] = 1
        feeds = {"input_ids": input_ids, "attention_mask": mask, "pixel_values": _DUMMY_PIXELS}
        with self._lock:
            out = self._sess.run(["text_embeds"], feeds)[0]
        return np.asarray(out, dtype=np.float32)


def iter_image_files(root: Path, excluded: set[str]) -> Iterator[os.DirEntry[str]]:
    """遍历 root 下所有图片文件（跳过被排除的目录名与符号链接目录）。"""
    from .store import IMAGE_EXTS

    stack = [root]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name not in excluded and not entry.is_junction():
                                stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False) and os.path.splitext(entry.name)[1].lower() in IMAGE_EXTS:
                            yield entry
                    except OSError:
                        continue
        except OSError:
            continue


def file_sha256(path: str | Path) -> str:  # 别名，便于索引器调用
    return sha256_file(path)


__all__ = [
    "EMB_DIM",
    "ModelNotReady",
    "ModelRunner",
    "date_taken",
    "iter_image_files",
    "load_image",
    "make_thumb",
    "preprocess",
    "sha256_file",
]
