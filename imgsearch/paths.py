"""数据目录约定：所有可变数据都放在 %LOCALAPPDATA%\\ImgSearch 下。

可用环境变量 IMGSEARCH_DATA_DIR 覆盖（测试或便携模式）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "ImgSearch"
APP_TITLE = "ImgSearch 图片搜索"


def is_frozen() -> bool:
    return getattr(sys, "frozen", False)


def app_dir() -> Path:
    """程序所在目录（打包后是 exe 目录，源码运行时是仓库根目录）。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def data_dir() -> Path:
    env = os.environ.get("IMGSEARCH_DATA_DIR")
    base = Path(env) if env else Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP_NAME
    return base.resolve()


def model_dir() -> Path:
    return data_dir() / "model"


def thumbs_dir() -> Path:
    return data_dir() / "thumbs"


def logs_dir() -> Path:
    return data_dir() / "logs"


def db_path() -> Path:
    return data_dir() / "imgsearch.db"


def ui_dir() -> Path:
    """网页界面文件：打包后位于 PyInstaller 的 _internal 目录（sys._MEIPASS），源码运行时在包内。"""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", app_dir() / "_internal")) / "ui"
    return Path(__file__).resolve().parent / "ui"


def runtime_file() -> Path:
    return data_dir() / "runtime.json"


def ensure_dirs() -> None:
    for d in (data_dir(), model_dir(), thumbs_dir(), logs_dir()):
        d.mkdir(parents=True, exist_ok=True)
