"""Draw the app icon (#132): packaging/canvas-getter.png (Linux, 256 px) and packaging/canvas-getter.ico (Windows).

    .venv/bin/python packaging/make_icons.py

Needs Pillow (in the [ocr] extra, or pip install pillow). The icons are committed, so the
installer builds do not need Pillow. macOS uses PyInstaller's default icon for now.
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent


def draw(size: int = 256) -> Image.Image:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    d.rounded_rectangle((8, 8, size - 8, size - 8), radius=size // 6, fill=(11, 87, 183, 255))
    d.rectangle((size * 0.28, size * 0.2, size * 0.72, size * 0.8), fill=(255, 255, 255, 255))
    for n in range(4):
        y = size * (0.32 + n * 0.12)
        d.rectangle((size * 0.35, y, size * 0.65, y + size * 0.035), fill=(11, 87, 183, 255))
    font = ImageFont.load_default(size=size // 7)
    d.text((size * 0.5, size * 0.9), "Canvas Getter", fill=(255, 255, 255, 255), font=font, anchor="mm")
    return image


if __name__ == "__main__":
    icon = draw()
    icon.save(HERE / "canvas-getter.png")
    icon.save(HERE / "canvas-getter.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote", HERE / "canvas-getter.png", "and", HERE / "canvas-getter.ico")
