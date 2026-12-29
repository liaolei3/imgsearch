"""搜索层测试：用手工构造的向量验证排序、筛选、严格模式与相似合并（不加载模型）。"""

from __future__ import annotations

import numpy as np
import pytest

from imgsearch import paths
from imgsearch.search import SearchIndex
from imgsearch.store import Store


def _unit(*vals: float) -> np.ndarray:
    v = np.zeros(512, dtype=np.float32)
    v[: len(vals)] = vals
    return v / np.linalg.norm(v)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("IMGSEARCH_DATA_DIR", str(tmp_path / "data"))
    paths.ensure_dirs()
    s = Store(tmp_path / "test.db")
    f = s.add_folder(str(tmp_path / "pics"))
    items = [
        ("cat.jpg", _unit(1, 0, 0), ".jpg", 4000, 3000, 100.0, "same-a"),
        ("dog.jpg", _unit(0, 1, 0), ".jpg", 800, 600, 200.0, "same-b"),
        ("cat_small.png", _unit(0.9, 0.1, 0), ".png", 300, 200, 300.0, "same-c"),
        ("bird.png", _unit(0, 0, 1), ".png", 1920, 1080, 50.0, "same-d"),
        ("cat_copy.png", _unit(0.99, 0.01, 0), ".png", 500, 400, 400.0, "same-e"),
    ]
    ids = {}
    for name, emb, ext, w, h, date, sha in items:
        iid = s.upsert_pending(f["id"], str(tmp_path / "pics" / name), 1, date, ext)
        s.set_done(iid, emb, width=w, height=h, date_taken=date, sha256=sha, has_thumb=True)
        ids[name] = iid
    yield s, ids
    s.close()


def test_ranking_and_filters(env):
    s, _ = env
    idx = SearchIndex(s)
    res, total = idx.search(_unit(1, 0, 0), collapse=False)
    assert total == 5
    assert [r["filename"] for r in res[:2]] == ["cat.jpg", "cat_copy.png"]
    assert res[0]["score"] > res[-1]["score"]

    res, total = idx.search(_unit(1, 0, 0), exts=[".png"], collapse=False)
    assert total == 3 and all(r["ext"] == ".png" for r in res)

    res, total = idx.search(_unit(1, 0, 0), min_w=1000, min_h=1000, collapse=False)
    assert total == 2 and {r["filename"] for r in res} == {"cat.jpg", "bird.png"}

    res, total = idx.search(_unit(1, 0, 0), name="cat", collapse=False)
    assert total == 3 and all("cat" in r["filename"] for r in res)

    res, total = idx.search(_unit(1, 0, 0), date_from=150, date_to=350, collapse=False)
    assert {r["filename"] for r in res} == {"dog.jpg", "cat_small.png"}

    res, total = idx.search(_unit(1, 0, 0), folder_ids=[999])
    assert total == 0


def test_strict_and_collapse_and_paging(env):
    s, _ = env
    idx = SearchIndex(s)
    q = _unit(1, 0, 0)
    _, loose = idx.search(q)
    res, strict = idx.search(q, strict_ratio=0.9, strict_min=0.0)
    assert strict < loose and all(r["score"] >= res[0]["score"] * 0.9 for r in res)

    # cat_copy 与 cat 几乎相同 → 合并后只剩一个
    res, total = idx.search(q, collapse=True, collapse_threshold=0.97)
    names = [r["filename"] for r in res]
    assert names.count("cat_copy.png") + names.count("cat.jpg") == 1
    res2, _ = idx.search(q, collapse=False)
    assert len(res2) == 5

    page1, _ = idx.search(q, offset=0, limit=2, collapse=False)
    page2, _ = idx.search(q, offset=2, limit=2, collapse=False)
    assert [r["filename"] for r in page1 + page2] == [r["filename"] for r in res2][:4]

    recent, total = idx.recent(0, 10)
    assert total == 5 and recent[0]["filename"] == "cat_copy.png"  # 日期最新


def test_dirty_refresh(env):
    s, _ = env
    idx = SearchIndex(s)
    assert idx.size() == 5
    iid = s.upsert_pending(s.list_folders()[0]["id"], "pics/new.png", 1, 1.0, ".png")
    s.set_done(iid, _unit(0, 1, 0), width=1, height=1, date_taken=1.0, sha256="n", has_thumb=False)
    assert idx.size() == 5  # 未标记脏之前不会自动看到新图
    idx.mark_dirty()
    assert idx.size() == 6
