"""Generate a local Windows icon for the desktop shortcut."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "app" / "static" / "app.ico"


def lerp(a: int, b: int, t: float) -> int:
    return int(a + (b - a) * t)


def make_icon() -> None:
    size = 256
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gradient = Image.new("RGBA", (size, size))
    draw_gradient = ImageDraw.Draw(gradient)
    start = (56, 189, 248)
    end = (109, 40, 217)
    for y in range(size):
        t = y / (size - 1)
        color = tuple(lerp(start[i], end[i], t) for i in range(3)) + (255,)
        draw_gradient.line([(0, y), (size, y)], fill=color)

    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((8, 8, 248, 248), radius=62, fill=255)
    image.paste(gradient, (0, 0), mask)

    draw = ImageDraw.Draw(image)
    draw.ellipse((183, 35, 213, 65), fill=(253, 224, 71, 255))
    font_path = Path("C:/Windows/Fonts/segoeuib.ttf")
    if not font_path.exists():
        font_path = Path("C:/Windows/Fonts/arialbd.ttf")
    font = ImageFont.truetype(str(font_path), 118)
    draw.text((128, 137), "AI", font=font, fill=(255, 255, 255, 255), anchor="mm")
    draw.rounded_rectangle((59, 198, 197, 211), radius=6, fill=(255, 255, 255, 170))
    image.save(OUTPUT, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])


if __name__ == "__main__":
    make_icon()
    print(OUTPUT)
