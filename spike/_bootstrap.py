"""开发机辅助：在导入 onnxruntime 之前预加载新版 VC++ 运行库。

这台开发机的 System32\\msvcp140.dll 是 2018 年的 14.16 版，onnxruntime 1.3x 导入时会直接崩溃。
`msvc-runtime` 包把 14.5x 版的 DLL 装在虚拟环境根目录；这里用完整路径提前加载，
Windows 加载器之后会复用已加载的模块，从而绕过 System32 里的旧版本。
正式软件把同样的 DLL 放在 exe 同目录，并在启动时调用同样的预加载逻辑。
"""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

_VC_DLLS = (
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "concrt140.dll",
    "vcomp140.dll",
)


def preload_vc_runtime(dll_dir: str | Path | None = None) -> list[str]:
    """预加载 dll_dir 下的 VC++ 运行库；返回成功加载的文件名列表。失败静默跳过。"""
    base = Path(dll_dir) if dll_dir else Path(sys.prefix)
    loaded: list[str] = []
    for name in _VC_DLLS:
        p = base / name
        if not p.exists():
            continue
        try:
            ctypes.WinDLL(str(p))
            loaded.append(name)
        except OSError:
            pass
    return loaded
