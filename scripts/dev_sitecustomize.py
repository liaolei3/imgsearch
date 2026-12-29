"""开发机专用：在虚拟环境的每个 Python 进程启动时预加载新版 VC++ 运行库。

这台开发机 System32 里的 msvcp140.dll 是 2018 年的旧版，onnxruntime 导入即崩溃；
PyInstaller 的隔离子进程也会导入 onnxruntime，所以必须在解释器启动阶段就预加载。
由 scripts/build.ps1 复制到 .venv/Lib/site-packages/sitecustomize.py，不会进入发布包。
"""

import ctypes
import sys
from pathlib import Path

for _name in ("msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "concrt140.dll", "vcomp140.dll"):
    _p = Path(sys.prefix) / _name
    if _p.exists():
        try:
            ctypes.WinDLL(str(_p))
        except OSError:
            pass
