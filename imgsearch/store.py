"""SQLite 存储层：文件夹、图片元数据、向量。

并发模型：单个连接 + 可重入锁；索引线程写入，服务线程读取，本机单用户场景足够。
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Iterable
from pathlib import Path

import numpy as np

from . import paths

SCHEMA_VERSION = 1
STATUS_PENDING, STATUS_DONE, STATUS_FAILED = 0, 1, 2
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS folders (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  path TEXT NOT NULL UNIQUE,
  added_at REAL NOT NULL,
  last_scan REAL,
  unavailable INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS images (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  path_key TEXT NOT NULL UNIQUE,
  path TEXT NOT NULL,
  filename TEXT NOT NULL,
  ext TEXT NOT NULL,
  size INTEGER NOT NULL,
  mtime REAL NOT NULL,
  width INTEGER,
  height INTEGER,
  date_taken REAL,
  sha256 TEXT,
  dup_of INTEGER REFERENCES images(id) ON DELETE SET NULL,
  emb BLOB,
  has_thumb INTEGER NOT NULL DEFAULT 0,
  status INTEGER NOT NULL DEFAULT 0,
  error TEXT,
  indexed_at REAL
);
CREATE INDEX IF NOT EXISTS images_status ON images(status);
CREATE INDEX IF NOT EXISTS images_sha ON images(sha256);
CREATE INDEX IF NOT EXISTS images_date ON images(date_taken);
CREATE TABLE IF NOT EXISTS image_folders (
  folder_id INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
  image_id INTEGER NOT NULL REFERENCES images(id) ON DELETE CASCADE,
  PRIMARY KEY (folder_id, image_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS image_folders_image ON image_folders(image_id);
"""


def path_key(path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.normpath(os.fspath(path)))


def normalize_folder(path: str) -> str:
    return os.path.normpath(os.path.abspath(os.path.expanduser(path.strip().strip('"'))))


def thumb_path(image_id: int) -> Path:
    return paths.thumbs_dir() / f"{(image_id % 256):02x}" / f"{image_id}.jpg"


def emb_to_bytes(emb: np.ndarray) -> bytes:
    return np.ascontiguousarray(emb, dtype=np.float32).tobytes()


def emb_from_bytes(blob: bytes | None) -> np.ndarray | None:
    return np.frombuffer(blob, dtype=np.float32).copy() if blob else None


class Store:
    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else paths.db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.lock = threading.RLock()
        with self.lock, self.conn:
            self.conn.executescript(SCHEMA)
            self.conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
            )

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    # ---------- 文件夹 ----------

    def add_folder(self, path: str) -> sqlite3.Row:
        p = normalize_folder(path)
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT INTO folders(path, added_at) VALUES (?, ?) "
                "ON CONFLICT(path) DO NOTHING",
                (p, _now()),
            )
        return self.get_folder_by_path(p)

    def get_folder(self, folder_id: int) -> sqlite3.Row | None:
        with self.lock:
            return self.conn.execute("SELECT * FROM folders WHERE id=?", (folder_id,)).fetchone()

    def get_folder_by_path(self, path: str) -> sqlite3.Row | None:
        with self.lock:
            return self.conn.execute("SELECT * FROM folders WHERE path=?", (normalize_folder(path),)).fetchone()

    def list_folders(self) -> list[sqlite3.Row]:
        """每个文件夹附带：总数 / 已完成 / 待处理 / 失败 / 不可用。"""
        with self.lock:
            rows = self.conn.execute(
                """
                SELECT f.*, COUNT(i.id) AS total,
                       COALESCE(SUM(i.status = 1), 0) AS done,
                       COALESCE(SUM(i.status = 0), 0) AS pending,
                       COALESCE(SUM(i.status = 2), 0) AS failed
                FROM folders f
                LEFT JOIN image_folders l ON l.folder_id = f.id
                LEFT JOIN images i ON i.id = l.image_id
                GROUP BY f.id ORDER BY f.added_at
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def remove_folder(self, folder_id: int) -> list[int]:
        """删除文件夹及其独占的图片记录；返回被删除的图片 id（用于清理缩略图）。"""
        with self.lock, self.conn:
            orphan = [
                r["id"]
                for r in self.conn.execute(
                    "SELECT i.id FROM images i WHERE i.id IN (SELECT image_id FROM image_folders WHERE folder_id=?) "
                    "AND NOT EXISTS (SELECT 1 FROM image_folders o WHERE o.image_id=i.id AND o.folder_id<>?)",
                    (folder_id, folder_id),
                )
            ]
            self.conn.execute("DELETE FROM image_folders WHERE folder_id=?", (folder_id,))
            self.conn.execute("DELETE FROM images WHERE id NOT IN (SELECT image_id FROM image_folders)")
            self.conn.execute("DELETE FROM folders WHERE id=?", (folder_id,))
        return orphan

    def set_folder_scanned(self, folder_id: int, unavailable: bool) -> None:
        with self.lock, self.conn:
            self.conn.execute(
                "UPDATE folders SET last_scan=?, unavailable=? WHERE id=?", (_now(), int(unavailable), folder_id)
            )

    # ---------- 图片 ----------

    def get_image_by_key(self, key: str) -> sqlite3.Row | None:
        with self.lock:
            return self.conn.execute("SELECT * FROM images WHERE path_key=?", (key,)).fetchone()

    def get_image(self, image_id: int) -> sqlite3.Row | None:
        with self.lock:
            return self.conn.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone()

    def upsert_pending(self, folder_id: int, path: str, size: int, mtime: float, ext: str) -> int:
        """新增或更新（文件变化时重置为待处理）；同时建立与文件夹的关联。返回图片 id。"""
        key = path_key(path)
        filename = os.path.basename(path)
        with self.lock, self.conn:
            row = self.conn.execute("SELECT id, size, mtime, status FROM images WHERE path_key=?", (key,)).fetchone()
            if row is None:
                cur = self.conn.execute(
                    "INSERT INTO images(path_key, path, filename, ext, size, mtime, status) VALUES (?,?,?,?,?,?,?)",
                    (key, path, filename, ext, size, mtime, STATUS_PENDING),
                )
                image_id = int(cur.lastrowid)
            else:
                image_id = row["id"]
                if row["size"] != size or abs(row["mtime"] - mtime) > 1e-6 or row["status"] == STATUS_FAILED:
                    self.conn.execute(
                        "UPDATE images SET path=?, size=?, mtime=?, status=?, error=NULL, emb=NULL, dup_of=NULL, "
                        "sha256=NULL WHERE id=?",
                        (path, size, mtime, STATUS_PENDING, image_id),
                    )
            self.conn.execute(
                "INSERT OR IGNORE INTO image_folders(folder_id, image_id) VALUES (?,?)", (folder_id, image_id)
            )
        return image_id

    def link_folder(self, folder_id: int, image_id: int) -> None:
        with self.lock, self.conn:
            self.conn.execute(
                "INSERT OR IGNORE INTO image_folders(folder_id, image_id) VALUES (?,?)", (folder_id, image_id)
            )

    def forget_missing(self, folder_id: int, seen_ids: Iterable[int]) -> list[int]:
        """删除该文件夹下本次扫描没有再见到的图片关联；返回因此变得孤立而被删除的图片 id。"""
        with self.lock, self.conn:
            self.conn.execute("CREATE TEMP TABLE IF NOT EXISTS seen(image_id INTEGER PRIMARY KEY)")
            self.conn.execute("DELETE FROM seen")
            self.conn.executemany("INSERT OR IGNORE INTO seen VALUES (?)", [(int(i),) for i in seen_ids])
            orphan = [
                r["id"]
                for r in self.conn.execute(
                    "SELECT i.id FROM images i JOIN image_folders l ON l.image_id=i.id WHERE l.folder_id=? "
                    "AND i.id NOT IN (SELECT image_id FROM seen) "
                    "AND NOT EXISTS (SELECT 1 FROM image_folders o WHERE o.image_id=i.id AND o.folder_id<>?)",
                    (folder_id, folder_id),
                )
            ]
            self.conn.execute(
                "DELETE FROM image_folders WHERE folder_id=? AND image_id NOT IN (SELECT image_id FROM seen)",
                (folder_id,),
            )
            self.conn.execute("DELETE FROM images WHERE id NOT IN (SELECT image_id FROM image_folders)")
            self.conn.execute("DELETE FROM seen")
        return orphan

    def pending_batch(self, limit: int = 256) -> list[sqlite3.Row]:
        """待处理图片，按修改时间从新到旧。"""
        with self.lock:
            return self.conn.execute(
                "SELECT * FROM images WHERE status=? ORDER BY mtime DESC LIMIT ?", (STATUS_PENDING, limit)
            ).fetchall()

    def count_pending(self) -> int:
        with self.lock:
            return int(self.conn.execute("SELECT COUNT(*) FROM images WHERE status=?", (STATUS_PENDING,)).fetchone()[0])

    def set_done(
        self,
        image_id: int,
        emb: np.ndarray | None,
        *,
        width: int | None,
        height: int | None,
        date_taken: float | None,
        sha256: str | None,
        has_thumb: bool,
    ) -> None:
        with self.lock, self.conn:
            self.conn.execute(
                "UPDATE images SET emb=?, width=?, height=?, date_taken=?, sha256=?, has_thumb=?, status=?, "
                "error=NULL, indexed_at=? WHERE id=?",
                (
                    emb_to_bytes(emb) if emb is not None else None,
                    width,
                    height,
                    date_taken,
                    sha256,
                    int(has_thumb),
                    STATUS_DONE,
                    _now(),
                    image_id,
                ),
            )

    def set_failed(self, image_id: int, error: str) -> None:
        with self.lock, self.conn:
            self.conn.execute(
                "UPDATE images SET status=?, error=? WHERE id=?", (STATUS_FAILED, error[:500], image_id)
            )

    def find_duplicate(self, sha256: str, exclude_id: int) -> int | None:
        """已索引完成、内容相同的其它图片（主记录）。"""
        with self.lock:
            r = self.conn.execute(
                "SELECT id FROM images WHERE sha256=? AND status=? AND dup_of IS NULL AND id<>? ORDER BY id LIMIT 1",
                (sha256, STATUS_DONE, exclude_id),
            ).fetchone()
        return int(r["id"]) if r else None

    def set_duplicate(self, image_id: int, primary_id: int, sha256: str | None) -> None:
        """把 image_id 标记为 primary_id 的重复副本（同一内容的其它路径），并记录指纹以便列出全部路径。"""
        with self.lock, self.conn:
            self.conn.execute(
                "UPDATE images SET dup_of=?, status=?, error=NULL, indexed_at=?, sha256=COALESCE(?, sha256) WHERE id=?",
                (primary_id, STATUS_DONE, _now(), sha256, image_id),
            )

    def paths_of_duplicates(self, image_id: int) -> list[str]:
        with self.lock:
            r = self.conn.execute("SELECT sha256 FROM images WHERE id=?", (image_id,)).fetchone()
            if not r or not r["sha256"]:
                return []
            rows = self.conn.execute("SELECT path FROM images WHERE sha256=? ORDER BY id", (r["sha256"],)).fetchall()
        return [x["path"] for x in rows]

    def counts(self) -> dict:
        with self.lock:
            row = self.conn.execute(
                "SELECT COUNT(*) AS total, COALESCE(SUM(status=1),0) AS done, "
                "COALESCE(SUM(status=0),0) AS pending, COALESCE(SUM(status=2),0) AS failed FROM images"
            ).fetchone()
        return dict(row)

    # ---------- 搜索用的内存索引 ----------

    def load_index(self) -> dict:
        """所有已完成且非重复副本的图片：id、向量、日期、扩展名、尺寸、文件名。"""
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, path, emb, COALESCE(date_taken, mtime) AS d, ext, width, height, filename, has_thumb FROM images "
                "WHERE status=? AND dup_of IS NULL AND emb IS NOT NULL ORDER BY id",
                (STATUS_DONE,),
            ).fetchall()
        n = len(rows)
        emb = np.empty((n, 512), dtype=np.float32) if n else np.empty((0, 512), dtype=np.float32)
        for i, r in enumerate(rows):
            emb[i] = np.frombuffer(r["emb"], dtype=np.float32)
        return {
            "ids": np.array([r["id"] for r in rows], dtype=np.int64),
            "emb": emb,
            "dates": np.array([r["d"] for r in rows], dtype=np.float64),
            "exts": [r["ext"] for r in rows],
            "widths": np.array([r["width"] or 0 for r in rows], dtype=np.int64),
            "heights": np.array([r["height"] or 0 for r in rows], dtype=np.int64),
            "names": [r["filename"] for r in rows],
            "paths": [r["path"] for r in rows],
            "thumbs": np.array([bool(r["has_thumb"]) for r in rows], dtype=bool),
        }

    def ids_in_folders(self, folder_ids: list[int]) -> set[int]:
        with self.lock:
            rows = self.conn.execute(
                f"SELECT DISTINCT image_id FROM image_folders WHERE folder_id IN ({','.join('?' * len(folder_ids))})",
                folder_ids,
            ).fetchall()
        return {r["image_id"] for r in rows}

    def recent(self, offset: int, limit: int) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, path, filename, ext, size, mtime, date_taken, width, height, has_thumb FROM images "
                "WHERE status=? AND dup_of IS NULL ORDER BY COALESCE(date_taken, mtime) DESC, id DESC LIMIT ? OFFSET ?",
                (STATUS_DONE, limit, offset),
            ).fetchall()
        return [dict(r) for r in rows]

    def clear_index(self) -> list[int]:
        """清空所有图片与文件夹记录（不动设置和模型）；返回被清掉的图片 id。"""
        with self.lock, self.conn:
            ids = [r["id"] for r in self.conn.execute("SELECT id FROM images ORDER BY id")]
            self.conn.execute("DELETE FROM image_folders")
            self.conn.execute("DELETE FROM images")
            self.conn.execute("DELETE FROM folders")
        return ids


def _now() -> float:
    import time

    return time.time()
