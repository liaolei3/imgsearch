# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包规格：onedir、无控制台窗口、自带 VC++ 运行库、内置网页界面。

构建：uv run pyinstaller packaging/ImgSearch.spec --noconfirm --clean
"""

import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
UI = ROOT / "imgsearch" / "ui"
ICON = ROOT / "packaging" / "icon.ico"

# 随包携带的新版 VC++ 运行库（来自开发环境里的 msvc-runtime 包 + Python 自带的 vcruntime），
# 程序启动时会先预加载它们，避免老电脑 System32 里的旧版本导致 onnxruntime 崩溃。
BASE = Path(sys.base_prefix)
VC_FILES = ["msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "concrt140.dll", "vcomp140.dll",
            "vcruntime140.dll", "vcruntime140_1.dll"]
VC_DLLS = []
for _n in VC_FILES:
    _p = Path(sys.prefix) / _n
    if not _p.exists():
        _p = BASE / _n
    if _p.exists():
        VC_DLLS.append((str(_p), "."))
VC_NAMES = {Path(s).name.lower(): os.path.normcase(s) for s, _ in VC_DLLS}

datas = [(str(p), "ui/" + p.parent.relative_to(UI).as_posix()) for p in UI.rglob("*") if p.is_file()]

hidden = collect_submodules("pystray") + [
    "tkinter", "tkinter.filedialog", "tkinter.messagebox",
    "uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets.auto", "uvicorn.lifespan.on",
    "onnxruntime.capi", "pillow_heif", "PIL._tkinter_finder",
]

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT)],
    binaries=VC_DLLS,
    datas=datas,
    hiddenimports=hidden,
    excludes=["pytest", "ruff", "_pytest", "IPython", "matplotlib", "scipy", "pandas", "tkinter.test"],
    noarchive=False,
)
# PyInstaller 可能把 System32 里的旧版 vcruntime140.dll 收进来；统一替换成我们指定的版本。
a.binaries = TOC([(d, s, k) for d, s, k in a.binaries
                  if Path(d).name.lower() not in VC_NAMES or os.path.normcase(s) == VC_NAMES[Path(d).name.lower()]])
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ImgSearch",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON) if ICON.exists() else None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ImgSearch",
)
