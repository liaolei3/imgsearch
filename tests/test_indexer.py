"""索引器测试：用假模型跑完整的扫描 → 解码 → 去重 → 缩略图 → 续扫流程。"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from imgsearch import paths
from imgsearch.config import SettingsStore
from imgsearch.indexer import Indexer
from imgsearch.store import Store, thumb_path


class FakeModel:
    """按图片左上角像素颜色给出确定性的向量。"""

    def encode_images(self, batch: np.ndarray) -> np.ndarray:
        out = np.zeros((len(batch), 512), dtype=np.float32)
        for i, arr in enumerate(batch):
            out[i, :3] = arr[:, 0, 0]
            out[i] /= np.linalg.norm(out[i]) + 1e-9
        return out


def _png(path: Path, color) -> None:
    Image.new("RGB", (64, 48), color).save(path)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("IMGSEARCH_DATA_DIR", str(tmp_path / "data"))
    paths.ensure_dirs()
    settings = SettingsStore()
    pics = tmp_path / "pics"
    (pics / "sub").mkdir(parents=True)
    (pics / "sub" / "deep" / "deeper").mkdir(parents=True)
    (pics / "node_modules" / "pkg").mkdir(parents=True)
    _png(pics / "red.jpg", (255, 0, 0))
    _png(pics / "sub" / "blue.png", (0, 0, 255))
    _png(pics / "sub" / "deep" / "deeper" / "green.png", (0, 255, 0))  # 多级子文件夹，应被递归扫描到
    _png(pics / "node_modules" / "pkg" / "icon.png", (0, 255, 0))  # 应被排除
    Image.new("RGB", (32, 32), (0, 0, 0)).save(pics / "app.ico", format="ICO")  # ico 格式不再支持
    shutil.copy(pics / "red.jpg", pics / "sub" / "red_copy.jpg")  # 完全相同的文件
    (pics / "broken.jpg").write_bytes(b"not an image")
    store = Store(tmp_path / "test.db")
    yield store, settings, pics
    store.close()


def _run(indexer: Indexer) -> None:
    """启动一轮扫描 + 索引，等待它完成。"""
    c0 = indexer.cycles
    indexer.start()
    deadline = time.time() + 30
    while time.time() < deadline and indexer.cycles == c0:
        time.sleep(0.05)
    assert indexer.cycles > c0, f"索引未在时限内完成：{indexer.snapshot()}"
    assert indexer.store.count_pending() == 0


def test_full_index_cycle(env):
    store, settings, pics = env
    changes = []
    indexer = Indexer(store, FakeModel(), settings, on_change=lambda: changes.append(1))
    store.add_folder(str(pics))
    _run(indexer)
    rows = {r["filename"]: r for r in store.conn.execute("SELECT * FROM images")}
    assert rows["broken.jpg"]["status"] == 2
    assert rows["red_copy.jpg"]["dup_of"] == rows["red.jpg"]["id"] and rows["red_copy.jpg"]["emb"] is None
    assert rows["red.jpg"]["dup_of"] is None  # 更老的原件是主记录
    assert store.paths_of_duplicates(rows["red.jpg"]["id"]) == [rows["red.jpg"]["path"], rows["red_copy.jpg"]["path"]]
    assert rows["red.jpg"]["emb"] is not None and rows["red.jpg"]["width"] == 64
    assert thumb_path(rows["red.jpg"]["id"]).exists()
    assert "icon.png" not in rows
    assert "app.ico" not in rows
    assert "green.png" in rows and "deep" in rows["green.png"]["path"] and "deeper" in rows["green.png"]["path"]
    assert thumb_path(rows["green.png"]["id"]).exists()
    assert changes, "应有 on_change 通知"
    folder = store.list_folders()[0]
    assert (folder["done"], folder["failed"], folder["total"]) == (4, 1, 5)

    # 新增文件后重新扫描：只处理新文件
    _png(pics / "yellow.png", (255, 255, 0))
    _run(indexer)
    assert store.counts()["done"] == 5

    # 删除文件后重新扫描：记录与缩略图一并移除
    red_id = rows["red.jpg"]["id"]
    (pics / "red.jpg").unlink()
    (pics / "sub" / "red_copy.jpg").unlink()
    _run(indexer)
    assert store.get_image(red_id) is None
    assert not thumb_path(red_id).exists()
    assert "green.png" in {r["filename"] for r in store.conn.execute("SELECT filename FROM images")}
    assert "yellow.png" in {r["filename"] for r in store.conn.execute("SELECT filename FROM images")}


def test_unavailable_folder_and_pause(env):
    store, settings, pics = env
    indexer = Indexer(store, FakeModel(), settings)
    store.add_folder(str(pics / "missing"))
    _run(indexer)
    assert store.list_folders()[0]["unavailable"] == 1

    indexer.pause()
    f = store.add_folder(str(pics))
    indexer.start(f["id"])
    time.sleep(0.5)
    assert indexer.snapshot()["paused"] is True and indexer.paused()
    indexer.resume()
    deadline = time.time() + 20
    while time.time() < deadline and store.count_pending():
        time.sleep(0.1)
    assert store.count_pending() == 0
    indexer.stop()
