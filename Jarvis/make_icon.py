"""Рисует значок приложения (build/jarvis.ico) тем же стилем, что и значок в трее."""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def draw(size=512):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    u = size / 64
    d.ellipse((2 * u, 2 * u, 62 * u, 62 * u), fill=(6, 18, 36, 255), outline=(0, 229, 255, 255), width=round(4 * u))
    d.ellipse((12 * u, 12 * u, 52 * u, 52 * u), outline=(0, 229, 255, 110), width=round(1.5 * u))
    d.ellipse((20 * u, 20 * u, 44 * u, 44 * u), fill=(0, 229, 255, 235))
    d.ellipse((26 * u, 24 * u, 34 * u, 31 * u), fill=(190, 250, 255, 255))
    return img


def main(target):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    draw().resize((256, 256), Image.LANCZOS).save(target, format="ICO", sizes=SIZES)
    print("Icon:", target, target.stat().st_size, "bytes")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "build/jarvis.ico")
