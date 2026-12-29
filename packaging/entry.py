"""PyInstaller 入口脚本。

不能直接把 imgsearch/__main__.py 交给 PyInstaller：它会把该文件当作顶层脚本执行，
里面的相对导入会报 "attempted relative import with no known parent package"。
"""

import sys

from imgsearch.launcher import main

sys.exit(main())
