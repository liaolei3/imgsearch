"""生成程序图标 packaging/icon.ico（与 ui/icon.svg 同款：钴蓝圆角方块 + 白色取景框）。

用法：python scripts/make_icon.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[1] / "packaging" / "icon.ico"
COBALT = (33, 72, 230, 255)
WHITE = (255, 255, 255, 255)


def draw(size: int) -> Image.Image:
    s = size / 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4 * s, 4 * s, 60 * s, 60 * s), radius=10 * s, fill=COBALT)
    w = max(1, round(4 * s))
    corners = [
        [(18, 26), (18, 18), (26, 18)],
        [(38, 18), (46, 18), (46, 26)],
        [(46, 38), (46, 46), (38, 46)],
        [(26, 46), (18, 46), (18, 38)],
    ]
    for pts in corners:
        d.line([(round(x * s), round(y * s)) for x, y in pts], fill=WHITE, width=w, joint="curve")
    r = 5 * s
    d.ellipse((32 * s - r, 32 * s - r, 32 * s + r, 32 * s + r), fill=WHITE)
    return img


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    draw(256).save(OUT, format="ICO", sizes=[(s, s) for s in sizes])
    print(OUT, OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
