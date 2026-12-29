"""VC++ 运行库预加载。

onnxruntime 要求 VC++ 2019+ 运行库。部分电脑的 System32 里仍是 2018 年的 14.16 版，
导入 onnxruntime 会直接崩溃（0xC0000005），而且 os.add_dll_directory 无法覆盖它。
解决办法：在导入 onnxruntime 之前，用完整路径预加载随程序携带的新版 DLL；
Windows 加载器之后会复用已加载的同名模块。
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

_VC_DLLS = (
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "concrt140.dll",
    "vcomp140.dll",
)


def preload_vc_runtime() -> list[str]:
    """在程序目录（打包后）或虚拟环境根目录（源码运行）寻找并预加载新版运行库。"""
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent)
    if hasattr(sys, "prefix"):
        candidates.append(Path(sys.prefix))
    candidates.append(Path(sys.base_prefix))
    loaded: list[str] = []
    for base in candidates:
        for name in _VC_DLLS:
            p = base / name
            if not p.exists():
                continue
            try:
                ctypes.WinDLL(str(p))
                loaded.append(name)
            except OSError:
                pass
        if loaded:
            break
    return loaded
