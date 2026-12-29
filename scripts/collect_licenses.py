"""把发布包里用到的第三方包的许可证文本收集到 dist/licenses/。

用法：python scripts/collect_licenses.py dist/ImgSearch/licenses
"""

from __future__ import annotations

import importlib.metadata as md
import shutil
import sys
from pathlib import Path

# 随包分发、需要在发布包里附带许可证的主要组件
PACKAGES = [
    "onnxruntime", "numpy", "pillow", "pillow-heif", "tokenizers", "fastapi", "starlette", "uvicorn",
    "pydantic", "pydantic-core", "pystray", "anyio", "click", "h11", "typing-extensions", "annotated-types",
    "idna", "sniffio", "six", "python-multipart",
]


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    found = []
    for name in PACKAGES:
        try:
            dist = md.distribution(name)
        except md.PackageNotFoundError:
            continue
        files = [f for f in dist.files or [] if "dist-info" in str(f) and
                 any(k in str(f).lower() for k in ("license", "licence", "copying", "notice"))]
        for f in files:
            src = Path(dist.locate_file(f))
            if src.is_file():
                dest = out / f"{name.replace('-', '_')}-{src.name}"
                shutil.copy(src, dest)
        found.append(f"{name}=={dist.version}")
    (out / "MODEL-LICENSE.txt").write_text(
        "Chinese-CLIP (OFA-Sys/chinese-clip-vit-base-patch16)\n"
        "Licensed under the Apache License, Version 2.0.\n"
        "The model file (onnx/model.onnx, ONNX conversion by Xenova) is downloaded at first run from\n"
        "https://modelscope.cn/models/Xenova/chinese-clip-vit-base-patch16\n"
        "Source: https://github.com/OFA-Sys/Chinese-CLIP\n\n"
        "Apache License 2.0: https://www.apache.org/licenses/LICENSE-2.0\n",
        encoding="utf-8",
    )
    (out / "VERSIONS.txt").write_text("\n".join(sorted(found)) + "\n", encoding="utf-8")
    print(f"licenses: {len(list(out.iterdir()))} files -> {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
