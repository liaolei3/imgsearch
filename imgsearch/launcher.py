"""程序入口：单实例、日志、启动本地服务、系统托盘、打开浏览器。

用法：
    python -m imgsearch                 # 正常启动（托盘 + 浏览器）
    python -m imgsearch --no-tray       # 开发调试：前台运行服务，Ctrl+C 退出
    python -m imgsearch --no-browser    # 不自动打开浏览器
    python -m imgsearch --data-dir D:\\x # 指定数据目录
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import secrets
import socket
import sys
import threading
import webbrowser
from pathlib import Path

from . import __version__, paths

log = logging.getLogger(__name__)

DEFAULT_PORT = 17860
MUTEX_NAME = "Local\\ImgSearch-SingleInstance"
_MUTEX_HANDLE = None


# ---------- 基础设施 ----------

def redirect_std_streams() -> None:
    """窗口模式下 sys.stdout/stderr 为 None，第三方库写日志会出错；改成 devnull。"""
    devnull = open(os.devnull, "w")  # noqa: SIM115
    if sys.stdout is None:
        sys.stdout = devnull
    if sys.stderr is None:
        sys.stderr = devnull


def setup_logging() -> None:
    paths.ensure_dirs()
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in list(root.handlers):
        root.removeHandler(h)
    handler = logging.FileHandler(paths.logs_dir() / "imgsearch.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(handler)


def acquire_single_instance() -> bool:
    """成功返回 True；已有实例在运行返回 False。"""
    global _MUTEX_HANDLE
    if os.name != "nt":
        return True
    k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    _MUTEX_HANDLE = k32.CreateMutexW(None, False, MUTEX_NAME)
    return k32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


def find_port(start: int) -> int:
    for port in range(start, start + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 0


def open_browser(url: str) -> None:
    try:
        # PyInstaller 的 bootloader 会改写 DLL 搜索路径并影响子进程，打开浏览器前复位
        if os.name == "nt":
            ctypes.windll.kernel32.SetDllDirectoryW(None)  # type: ignore[attr-defined]
        webbrowser.open(url)
    except Exception as e:  # noqa: BLE001
        log.warning("打开浏览器失败：%s", e)


def open_existing_instance() -> bool:
    try:
        info = json.loads(paths.runtime_file().read_text(encoding="utf-8"))
        url = f"http://127.0.0.1:{info['port']}/?token={info['token']}"
        with socket.create_connection(("127.0.0.1", info["port"]), timeout=0.5):
            pass
        open_browser(url)
        return True
    except (OSError, ValueError, KeyError):
        return False


# ---------- 托盘 ----------

def _tray_image():
    from PIL import Image, ImageDraw

    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4, 4, 60, 60), radius=10, fill=(33, 72, 230, 255))
    white = (255, 255, 255, 255)
    for pts in (
        ((18, 26), (18, 18), (26, 18)),
        ((38, 18), (46, 18), (46, 26)),
        ((46, 38), (46, 46), (38, 46)),
        ((26, 46), (18, 46), (18, 38)),
    ):
        d.line(pts, fill=white, width=4, joint="curve")
    d.ellipse((27, 27, 37, 37), fill=white)
    return img


def run_tray(app, url: str, on_exit) -> None:
    import pystray

    def toggle_index(_icon, _item):
        if app.indexer.paused():
            app.indexer.resume()
        else:
            app.indexer.pause()
        _icon.update_menu()

    menu = pystray.Menu(
        pystray.MenuItem(lambda _i: f"ImgSearch {__version__}", None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("打开界面", lambda _i: open_browser(url), default=True),
        pystray.MenuItem(lambda _i: ("继续索引" if app.indexer.paused() else "暂停索引"), toggle_index),
        pystray.MenuItem("打开日志文件夹", lambda _i: os.startfile(str(paths.logs_dir()))),  # type: ignore[attr-defined]
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("退出", lambda _i: (on_exit(), _exit())),
    )
    icon = pystray.Icon("imgsearch", _tray_image(), "ImgSearch 图片搜索", menu)
    icon.run()


def _exit() -> None:
    os._exit(0)


# ---------- 主流程 ----------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ImgSearch 图片搜索")
    ap.add_argument("--no-tray", action="store_true", help="前台运行服务，不显示托盘")
    ap.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    ap.add_argument("--data-dir", default=None, help="数据目录（默认 %%LOCALAPPDATA%%\\ImgSearch）")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    a = ap.parse_args(argv)

    if a.data_dir:
        os.environ["IMGSEARCH_DATA_DIR"] = str(Path(a.data_dir).resolve())
    redirect_std_streams()
    setup_logging()
    log.info("ImgSearch %s 启动（frozen=%s）", __version__, getattr(sys, "frozen", False))

    if not acquire_single_instance():
        log.info("已有实例在运行，打开其界面后退出")
        open_existing_instance()
        return 0

    import uvicorn

    from .app import App
    from .server import create_app

    app = App()
    token = secrets.token_urlsafe(24)
    port = find_port(a.port)
    if not port:
        log.error("找不到可用端口")
        return 2
    api = create_app(app, token, port)
    config = uvicorn.Config(api, host="127.0.0.1", port=port, log_config=None, access_log=False, log_level="warning")
    server = uvicorn.Server(config)
    url = f"http://127.0.0.1:{port}/?token={token}"

    def shutdown() -> None:
        app.shutdown()
        server.should_exit = True

    if a.no_tray:
        paths.runtime_file().write_text(json.dumps({"port": port, "token": token, "pid": os.getpid()}), encoding="utf-8")
        threading.Thread(target=app.start, daemon=True).start()
        print(f"ImgSearch 运行中：{url}", flush=True)
        try:
            server.run()
        except KeyboardInterrupt:
            pass
        finally:
            app.shutdown()
            paths.runtime_file().unlink(missing_ok=True)
        return 0

    threading.Thread(target=server.run, name="imgsearch-server", daemon=True).start()
    while not server.started:
        import time

        time.sleep(0.05)
    paths.runtime_file().write_text(json.dumps({"port": port, "token": token, "pid": os.getpid()}), encoding="utf-8")
    threading.Thread(target=app.start, daemon=True).start()
    if app.settings.data.open_browser_on_start and not a.no_browser:
        threading.Timer(0.8, open_browser, args=(url,)).start()
    try:
        run_tray(app, url, shutdown)
    finally:
        shutdown()
        paths.runtime_file().unlink(missing_ok=True)
        os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
