"""搜索层：把所有向量读进内存，用矩阵乘法做相似度检索并套用筛选条件。"""

from __future__ import annotations

import logging
import threading
import time

import numpy as np

from .store import Store

log = logging.getLogger(__name__)


class SearchIndex:
    def __init__(self, store: Store) -> None:
        self.store = store
        self._lock = threading.Lock()
        self._dirty = True
        self._data: dict | None = None
        self._ext_codes: dict[str, int] = {}
        self._ext_arr = np.empty(0, dtype=np.int16)
        self._names_lower: list[str] = []
        self.load_seconds = 0.0

    # ---------- 维护 ----------

    def mark_dirty(self) -> None:
        self._dirty = True

    def refresh_if_dirty(self) -> None:
        if not self._dirty:
            return
        with self._lock:
            if not self._dirty:
                return
            t0 = time.time()
            self._data = self.store.load_index()
            self._ext_codes = {e: i for i, e in enumerate(sorted(set(self._data["exts"])))}
            self._ext_arr = np.array([self._ext_codes[e] for e in self._data["exts"]], dtype=np.int16)
            self._names_lower = [n.lower() for n in self._data["names"]]
            self._dirty = False
            self.load_seconds = time.time() - t0
            log.info("搜索索引已加载：%d 张，%.2fs", len(self._data["ids"]), self.load_seconds)

    def size(self) -> int:
        self.refresh_if_dirty()
        assert self._data is not None
        return len(self._data["ids"])

    # ---------- 查询 ----------

    def search(
        self,
        q: np.ndarray,
        *,
        folder_ids: list[int] | None = None,
        date_from: float | None = None,
        date_to: float | None = None,
        exts: list[str] | None = None,
        min_w: int = 0,
        min_h: int = 0,
        name: str = "",
        strict_ratio: float | None = None,
        strict_min: float = 0.0,
        offset: int = 0,
        limit: int = 100,
        collapse: bool = True,
        collapse_threshold: float = 0.97,
    ) -> tuple[list[dict], int]:
        """返回 (结果列表, 符合条件的总数)。q 为已归一化的查询向量。

        collapse=True 时合并几乎一样的图（向量相似度 > 阈值，例如聊天软件保存的同一张图的多个尺寸副本），
        在排序后的前 offset+limit*2 个候选里去重，再做分页。
        """
        self.refresh_if_dirty()
        with self._lock:
            d = self._data
            assert d is not None
            n = len(d["ids"])
            if n == 0:
                return [], 0
            scores = d["emb"] @ q
            mask = np.ones(n, dtype=bool)
            if folder_ids:
                allowed = self.store.ids_in_folders(folder_ids)
                mask &= np.isin(d["ids"], np.fromiter(allowed, dtype=np.int64)) if allowed else False
            if date_from is not None:
                mask &= d["dates"] >= date_from
            if date_to is not None:
                mask &= d["dates"] <= date_to
            if exts:
                codes = [self._ext_codes[e] for e in exts if e in self._ext_codes]
                mask &= np.isin(self._ext_arr, codes) if codes else False
            if min_w:
                mask &= d["widths"] >= min_w
            if min_h:
                mask &= d["heights"] >= min_h
            needle = name.strip().lower()
            if needle:
                hits = np.fromiter((needle in x for x in self._names_lower), dtype=bool, count=n)
                mask &= hits
            top = float(scores.max()) if mask.any() else 0.0
            if strict_ratio is not None:
                mask &= scores >= max(top * strict_ratio, strict_min)
            total = int(mask.sum())
            if total == 0:
                return [], 0
            window = offset + limit * 2 if collapse else offset + limit
            need = min(total, window)
            masked = np.where(mask, scores, -np.inf)
            part = np.argpartition(-masked, need - 1)[:need]
            part = part[np.argsort(-masked[part], kind="stable")]
            if collapse:
                part = self._collapse(d, part, collapse_threshold)
            part = part[offset : offset + limit]
            out = []
            for i in part:
                out.append(self._row(int(i), float(scores[i])))
            return out, total

    @staticmethod
    def _collapse(d: dict, order: np.ndarray, threshold: float) -> np.ndarray:
        kept: list[np.ndarray] = []
        out: list[int] = []
        for i in order:
            v = d["emb"][i]
            if any(float(np.dot(v, k)) > threshold for k in kept):
                continue
            kept.append(v)
            out.append(int(i))
        return np.array(out, dtype=np.int64)

    def recent(self, offset: int = 0, limit: int = 100, folder_ids: list[int] | None = None) -> tuple[list[dict], int]:
        self.refresh_if_dirty()
        with self._lock:
            d = self._data
            assert d is not None
            order = np.argsort(-d["dates"], kind="stable")
            if folder_ids:
                allowed = self.store.ids_in_folders(folder_ids)
                allow = np.isin(d["ids"], np.fromiter(allowed, dtype=np.int64)) if allowed else np.zeros(len(order), bool)
                order = order[allow[order]]
            total = len(order)
            out = [self._row(int(i), None) for i in order[offset : offset + limit]]
            return out, total

    def _row(self, i: int, score: float | None) -> dict:
        d = self._data
        assert d is not None
        image_id = int(d["ids"][i])
        return {
            "id": image_id,
            "filename": d["names"][i],
            "path": d["paths"][i],
            "ext": d["exts"][i],
            "width": int(d["widths"][i]),
            "height": int(d["heights"][i]),
            "date": float(d["dates"][i]),
            "has_thumb": bool(d["thumbs"][i]),
            "score": score,
        }
