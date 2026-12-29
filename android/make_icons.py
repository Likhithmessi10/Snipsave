"""Draw the app icon for the website and Android: python android/make_icons.py"""
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
RED = (238, 63, 43)


def mark(size, scale, background=RED):
    big = size * 4
    image = Image.new("RGBA", (big, big), (*background, 255) if background else (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    def at(x, y):  # design grid of 24, centred
        return (big / 2 + (x - 12) * scale * big / 24, big / 2 + (y - 12.3) * scale * big / 24)

    r = 1.5 * scale * big / 24
    corners = [at(5.8, 6.3), at(18.2, 6.3), at(12, 13.9)]
    draw.polygon(corners, fill="white")
    for i, (x, y) in enumerate(corners):  # rounded corners
        draw.line([corners[i], corners[(i + 1) % 3]], fill="white", width=int(2 * r))
        draw.ellipse([x - r, y - r, x + r, y + r], fill="white")
    x0, y0 = at(5, 18.7)
    x1, y1 = at(19, 21.3)
    draw.rounded_rectangle([x0, y0, x1, y1], (y1 - y0) / 2, fill="white")
    return image.resize((size, size), Image.LANCZOS)


icons = ROOT / "web" / "icons"
mark(192, .62).convert("RGB").save(icons / "icon-192.png")
mark(512, .62).convert("RGB").save(icons / "icon-512.png")
mark(512, .5).convert("RGB").save(icons / "icon-maskable-512.png")
mark(180, .62).convert("RGB").save(icons / "apple-touch-icon.png")
mark(432, .42, None).save(ROOT / "android/app/src/main/res/drawable-nodpi/icon.png")
