"""准备 100 张常见题材的测试图片（25 个类别 × 4 张），放到 test-images/。

图片来源：维基百科条目的配图（来自 Wikimedia Commons，自由版权）。
文件名使用不透露内容的编号，类别对应关系写在 test-images/manifest.csv 里，便于核对搜索效果。
下载时按 1024/1280 像素的缩略图获取，控制体积。

用法：python scripts/fetch_test_images.py [目标目录]
"""

from __future__ import annotations

import csv
import io
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
UA = "ImgSearchTestSet/1.0 (local test data; https://github.com/)"
API = "https://en.wikipedia.org/api/rest_v1/page/media-list/{title}"

# (中文类别, 主条目, 备用条目)
TOPICS = [
    ("猫", "Cat", ["Kitten"]),
    ("狗", "Dog", ["Puppy"]),
    ("鸟", "Bird", ["Bird photography"]),
    ("马", "Horse", ["Arabian horse"]),
    ("蝴蝶", "Butterfly", ["Monarch butterfly"]),
    ("花", "Flower", ["Rose"]),
    ("树", "Tree", ["Forest"]),
    ("山", "Mountain", ["Alps"]),
    ("海滩", "Beach", ["Coast"]),
    ("日落", "Sunset", ["Dusk"]),
    ("雪", "Snow", ["Snowman"]),
    ("汽车", "Car", ["Automobile"]),
    ("自行车", "Bicycle", ["Mountain bike"]),
    ("飞机", "Airplane", ["Boeing 747"]),
    ("火车", "Train", ["Railway"]),
    ("船", "Boat", ["Yacht"]),
    ("桥", "Bridge", ["Golden Gate Bridge"]),
    ("房屋", "House", ["Cottage"]),
    ("披萨", "Pizza", ["Neapolitan pizza"]),
    ("汉堡包", "Hamburger", ["Cheeseburger"]),
    ("咖啡", "Coffee", ["Latte"]),
    ("蛋糕", "Cake", ["Chocolate cake"]),
    ("水果", "Fruit", ["Apple", "Banana"]),
    ("书", "Book", ["Library"]),
    ("吉他", "Guitar", ["Acoustic guitar"]),
]
PER_TOPIC = 4

# 标题里出现这些词的大概率不是实物照片，跳过
BAD_WORDS = (
    "map", "range", "diagram", "scheme", "anatomy", "logo", "icon", "chart", "graph", "skull", "skeleton",
    "statue", "painting", "drawing", "illustration", "engraving", "lithograph", "coin", "stamp", "flag",
    "seal", "coat_of_arms", "locator", "blank", "symbol", "formula", "plan", "distribution", "phylogeny",
    "cladogram", "taxonomy", "mural", "sculpture", "mosaic", "relief", "manuscript", "taxobox", "poster",
    "advertisement", "banknote", "script", "glyph", "lineart", "sketch", "cartoon", "comic", "pixel",
    "sprite", "screenshot", "table", "plot", "habitat", "in_art", "1830", "1800", "1900", "cover", "album",
    "single", "stamp", "explain", "x-ray", "microscope", "micrograph", "bone", "muscle",
)


def fetch_json(url: str) -> dict:
    last: Exception | None = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"请求失败 {url}: {last!r}")


def pick_url(item: dict) -> str | None:
    """从 srcset 里选一个适合下载的地址：优先 1024/1280 宽的缩略图。"""
    srcset = item.get("srcset") or []
    if not srcset:
        return None
    by_scale = {s.get("scale"): s.get("src") for s in srcset if s.get("src")}
    for scale in ("2x", "1.5x", "1x"):
        src = by_scale.get(scale)
        if src and "/thumb/" in src:
            return "https:" + src
    # 2x 指向原图（可能很大），退回 1x 缩略图
    src = by_scale.get("1x")
    if src:
        return "https:" + src
    return None


def candidates(article: str) -> list[dict]:
    data = fetch_json(API.format(title=urllib.parse.quote(article.replace(" ", "_"))))
    out = []
    for it in data.get("items", []):
        if it.get("type") != "image":
            continue
        title = it.get("title", "")
        low = title.lower()
        if not low.endswith((".jpg", ".jpeg", ".png")):
            continue
        if any(w in low for w in BAD_WORDS):
            continue
        url = pick_url(it)
        if url:
            out.append({"title": title, "url": url, "article": article})
    return out


def download(url: str, dest: Path) -> bool:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=90) as r:
            data = r.read()
        if len(data) < 20_000:
            return False
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
        with Image.open(io.BytesIO(data)) as im:
            if im.width < 400 or im.height < 300:
                return False
        dest.write_bytes(data)
        return True
    except Exception as e:  # noqa: BLE001
        print(f"   下载失败 {url[:90]}: {e}")
        return False


def main() -> int:
    dest_root = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "test-images"
    dest_root.mkdir(parents=True, exist_ok=True)
    for old in list(dest_root.glob("img_*")) + [dest_root / "manifest.csv"]:
        if old.is_file():
            old.unlink()
    used_titles: set[str] = set()
    manifest: list[dict] = []
    index = 0
    for zh, primary, fallbacks in TOPICS:
        got = 0
        articles = [primary, *fallbacks]
        for article in articles:
            if got >= PER_TOPIC:
                break
            try:
                cands = candidates(article)
            except Exception as e:  # noqa: BLE001
                print(f"  {zh} ({article}) 获取列表失败: {e}")
                continue
            for c in cands:
                if got >= PER_TOPIC:
                    break
                key = c["title"].lower()
                if key in used_titles:
                    continue
                ext = ".png" if c["title"].lower().endswith(".png") else ".jpg"
                index += 1
                dest = dest_root / f"img_{index:03d}{ext}"
                print(f"[{index:3d}/100] {zh} <- {article}: {c['title']}", flush=True)
                if download(c["url"], dest):
                    used_titles.add(key)
                    manifest.append({
                        "文件名": dest.name, "类别": zh, "来源条目": article, "原图标题": c["title"],
                        "原图页面": "https://commons.wikimedia.org/wiki/" + urllib.parse.quote(c["title"].replace(" ", "_")),
                        "下载地址": c["url"],
                    })
                    got += 1
                    time.sleep(0.25)
                else:
                    index -= 1
        if got < PER_TOPIC:
            print(f"  !! 类别 {zh} 只拿到 {got} 张")
    with open(dest_root / "manifest.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["文件名", "类别", "来源条目", "原图标题", "原图页面", "下载地址"])
        w.writeheader()
        w.writerows(manifest)
    print(f"\n完成：{len(manifest)} 张 -> {dest_root}")
    return 0 if len(manifest) == len(TOPICS) * PER_TOPIC else 1


if __name__ == "__main__":
    sys.exit(main())
