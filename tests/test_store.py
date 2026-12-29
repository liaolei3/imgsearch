"""存储层单元测试（不加载模型）。"""

from __future__ import annotations

import numpy as np
import pytest

from imgsearch import paths, store


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("IMGSEARCH_DATA_DIR", str(tmp_path / "data"))
    paths.ensure_dirs()
    s = store.Store(tmp_path / "test.db")
    yield s
    s.close()


def test_folder_and_image_lifecycle(db):
    f = db.add_folder("C:\\Users\\x\\Pictures\\")
    assert f["path"].endswith("Pictures")
    assert db.add_folder(r"C:\Users\x\Pictures")["id"] == f["id"]  # 同一文件夹不重复

    iid = db.upsert_pending(f["id"], r"C:\Users\x\Pictures\a.jpg", 100, 1.0, ".jpg")
    assert db.upsert_pending(f["id"], r"C:\Users\x\Pictures\a.jpg", 100, 1.0, ".jpg") == iid
    emb = np.linspace(-1, 1, 512, dtype=np.float32)
    db.set_done(iid, emb, width=10, height=20, date_taken=None, sha256="abc", has_thumb=True)
    folders = db.list_folders()
    assert folders[0]["total"] == 1 and folders[0]["done"] == 1

    # 文件被修改 → 重新变为待处理
    db.upsert_pending(f["id"], r"C:\Users\x\Pictures\a.jpg", 200, 2.0, ".jpg")
    row = db.get_image(iid)
    assert row["status"] == store.STATUS_PENDING and row["emb"] is None
    assert db.count_pending() == 1

    # 扫描时没再见到 → 关联删除、记录删除
    assert db.forget_missing(f["id"], []) == [iid]
    assert db.get_image(iid) is None
    assert db.list_folders()[0]["total"] == 0


def test_two_folders_share_one_image(db):
    a = db.add_folder("D:/Photos")
    b = db.add_folder("D:/Photos/2026")
    iid = db.upsert_pending(a["id"], "D:/Photos/2026/x.png", 5, 1.0, ".png")
    db.upsert_pending(b["id"], "D:/Photos/2026/x.png", 5, 1.0, ".png")
    assert db.ids_in_folders([b["id"]]) == {iid}
    # 删除子文件夹：图片仍属于父文件夹，不应被删
    assert db.forget_missing(b["id"], [iid]) == []
    db.remove_folder(b["id"])
    assert db.get_image(iid) is not None
    # 删除父文件夹：图片孤立，被删除
    assert db.remove_folder(a["id"]) == [iid]
    assert db.get_image(iid) is None


def test_duplicates_and_index_loading(db):
    f = db.add_folder("D:/P")
    emb = np.ones(512, dtype=np.float32)
    a = db.upsert_pending(f["id"], "D:/P/a.jpg", 1, 1.0, ".jpg")
    db.set_done(a, emb, width=1, height=1, date_taken=5.0, sha256="same", has_thumb=False)
    b = db.upsert_pending(f["id"], "D:/P/b.jpg", 1, 2.0, ".jpg")
    primary = db.find_duplicate("same", exclude_id=b)
    assert primary == a
    db.set_duplicate(b, a, "same")
    assert db.paths_of_duplicates(a) == ["D:/P/a.jpg", "D:/P/b.jpg"]

    idx = db.load_index()
    assert idx["ids"].tolist() == [a]  # 重复副本不进入索引
    assert np.array_equal(idx["emb"][0], emb)
    assert idx["dates"].tolist() == [5.0]
    assert idx["names"] == ["a.jpg"]
    assert db.recent(0, 10)[0]["id"] == a
    assert db.clear_index() == [a, b]
    assert db.counts()["total"] == 0
