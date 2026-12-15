"""Draw the integration icon: a bus front with a clock badge.

Original artwork (not Winnipeg Transit's logo) on Winnipeg Transit blue #00669b.
Regenerate with:  .venv/bin/python scripts/draw_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

def icon(size: int, bg=(0x00, 0x66, 0x9B), fg=(255, 255, 255), accent=(255, 183, 3)) -> Image.Image:
    S = 4  # supersample
    W = size * S
    im = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    u = W / 100  # 100-unit grid
    d.rounded_rectangle([0, 0, W - 1, W - 1], radius=22 * u, fill=bg)
    # bus body (front view)
    d.rounded_rectangle([22 * u, 16 * u, 70 * u, 74 * u], radius=9 * u, fill=fg)
    # windshield
    d.rounded_rectangle([27 * u, 26 * u, 65 * u, 48 * u], radius=4 * u, fill=bg)
    # destination sign
    d.rounded_rectangle([32 * u, 19.5 * u, 60 * u, 23.5 * u], radius=2 * u, fill=bg)
    # headlights
    for cx in (31, 61):
        d.ellipse([(cx - 3.5) * u, (58 - 3.5) * u, (cx + 3.5) * u, (58 + 3.5) * u], fill=bg)
    # bumper gap + wheels
    d.rectangle([22 * u, 66 * u, 70 * u, 68 * u], fill=bg)
    for x0 in (26, 58):
        d.rounded_rectangle([x0 * u, 72 * u, (x0 + 8) * u, 82 * u], radius=2.5 * u, fill=fg)
    # clock badge (bottom-right)
    cx, cy, r = 72 * u, 70 * u, 17 * u
    d.ellipse([cx - r - 3 * u, cy - r - 3 * u, cx + r + 3 * u, cy + r + 3 * u], fill=bg)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=accent)
    lw = int(3.4 * u)
    d.line([cx, cy, cx, cy - 10 * u], fill=bg, width=lw)
    d.line([cx, cy, cx + 7.5 * u, cy + 4 * u], fill=bg, width=lw)
    d.ellipse([cx - 2.4 * u, cy - 2.4 * u, cx + 2.4 * u, cy + 2.4 * u], fill=bg)
    return im.resize((size, size), Image.LANCZOS)

BRAND = Path(__file__).resolve().parent.parent / "custom_components" / "winnipeg_transit" / "brand"

if __name__ == "__main__":
    BRAND.mkdir(exist_ok=True)
    icon(256).save(BRAND / "icon.png", optimize=True)
    icon(512).save(BRAND / "icon@2x.png", optimize=True)
    print("wrote", BRAND / "icon.png", BRAND / "icon@2x.png")
