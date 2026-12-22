"""Draw the app icon (#132): a page with a download arrow, no letters, so it is clear at 16 px.

    .venv/bin/python packaging/make_icons.py

Writes packaging/canvas-getter.png (Linux, 256 px) and packaging/canvas-getter.ico (Windows).
Needs Pillow (in the [ocr] extra, or pip install pillow). The icons are committed, so the
installer builds do not need Pillow. macOS uses PyInstaller's default icon for now.
"""

from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
BLUE = (11, 87, 183, 255)
WHITE = (255, 255, 255, 255)
ICO_SIZES = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def draw(size: int = 256) -> Image.Image:
    big = size * 4  # drawn large, then shrunk, so the edges are smooth
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    d.rounded_rectangle((big * 0.03, big * 0.03, big * 0.97, big * 0.97), radius=big // 6, fill=BLUE)
    d.rounded_rectangle((big * 0.22, big * 0.14, big * 0.78, big * 0.86), radius=big // 24, fill=WHITE)
    d.rectangle((big * 0.44, big * 0.25, big * 0.56, big * 0.48), fill=BLUE)  # the arrow's shaft
    d.polygon(((big * 0.30, big * 0.46), (big * 0.70, big * 0.46), (big * 0.50, big * 0.66)), fill=BLUE)
    d.rectangle((big * 0.32, big * 0.71, big * 0.68, big * 0.77), fill=BLUE)  # what it lands on
    return image.resize((size, size), Image.Resampling.LANCZOS)


if __name__ == "__main__":
    icon = draw()
    icon.save(HERE / "canvas-getter.png")
    icon.save(HERE / "canvas-getter.ico", sizes=ICO_SIZES)
    print("wrote", HERE / "canvas-getter.png", "and", HERE / "canvas-getter.ico")
