"""收集本机真实图片作为基准测试集，输出 spike/output/manifest.json。

来源分两类：用户内容（截图、聊天图、项目素材）和软件自带图标（作为干扰项）。
用法：python spike/collect_images.py
"""

from __future__ import annotations

import json
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import IMAGE_EXTS, OUTPUT_DIR

USER = Path(r"C:\Users\l30084416.CHINA")
# (目录, 最多取多少张, 说明)
SOURCES = [
    (USER / ".codex" / ".tmp", 400, "AI 工具截图/临时图"),
    (USER / ".trae-cn" / "trae-browser-screenshots", 100, "AI 浏览器截图"),
    (USER / "Documents" / "Tencent Files", 500, "QQ 聊天图与表情"),
    (Path(r"D:\Tencent\xwechat_files"), 100, "微信图片"),
    (Path(r"D:\Projects"), 1500, "项目素材"),
    (USER / "Desktop", 100, "桌面"),
    (USER / "Pictures", 100, "图片"),
    (USER / "Downloads", 100, "下载"),
    (USER / "Documents", 200, "文档"),
    (USER / "CompShare" / ".agents", 300, "CompShare"),
    (USER / "AppData" / "Local" / "Temp", 200, "临时目录"),
    (Path(r"C:\Program Files (x86)\WeLink Meeting"), 300, "软件图标(干扰)"),
    (Path(r"C:\Program Files (x86)\Kingsoft"), 200, "软件图标(干扰)"),
    (Path(r"D:\QQ\versions"), 200, "软件图标(干扰)"),
    (Path(r"C:\Windows\SystemApps"), 200, "系统图标(干扰)"),
]


def walk(root: Path, limit: int, rng: random.Random) -> list[str]:
    hits: list[str] = []
    if not root.exists():
        return hits
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in {".git", "node_modules", "__pycache__"}]
        for fn in filenames:
            if os.path.splitext(fn)[1].lower() in IMAGE_EXTS:
                hits.append(os.path.join(dirpath, fn))
        if len(hits) >= limit * 6:
            break
    if len(hits) > limit:
        hits = rng.sample(hits, limit)
    return hits


def main() -> int:
    rng = random.Random(42)
    manifest: list[dict] = []
    seen: set[str] = set()
    for root, limit, label in SOURCES:
        for p in walk(root, limit, rng):
            key = os.path.normcase(p)
            if key in seen:
                continue
            seen.add(key)
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            manifest.append({"path": p, "size": size, "source": label})
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUTPUT_DIR / "manifest.json"
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=0), encoding="utf-8")
    by_src: dict[str, int] = {}
    for m in manifest:
        by_src[m["source"]] = by_src.get(m["source"], 0) + 1
    print(f"manifest: {len(manifest)} 张 → {out}")
    for k, v in sorted(by_src.items(), key=lambda kv: -kv[1]):
        print(f"  {v:5d}  {k}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
