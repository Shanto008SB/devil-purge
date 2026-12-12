#!/usr/bin/env python3
"""
Regenerate installer/assets/devil_purge.ico + .png.

    python installer/make_icon.py

Kept in the repo so the icon can be rebuilt after a design tweak without any
external tool (only Pillow is needed).
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ASSETS = Path(__file__).resolve().parent / "assets"
SIZES = [16, 24, 32, 48, 64, 128, 256]


def _tile(d: ImageDraw.ImageDraw, s: float, radius: float = 0.18) -> None:
    d.rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * radius),
                        fill=(13, 13, 15, 255))


def _skull(d: ImageDraw.ImageDraw, s: float, cx: float, cy: float,
           scale: float, detail: bool, eyes_only: bool = False) -> None:
    """Draw the skull. `detail=False` drops the jaw/teeth for tiny sizes."""
    rx, ry = s * 0.17 * scale, s * 0.155 * scale
    d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=(236, 236, 244, 255))

    if detail:
        jaw_w, jaw_h = s * 0.115 * scale, s * 0.075 * scale
        d.rounded_rectangle([cx - jaw_w, cy + ry * 0.45, cx + jaw_w,
                             cy + ry * 0.45 + jaw_h],
                            radius=max(1, int(s * 0.02 * scale)),
                            fill=(236, 236, 244, 255))
        for i in (-1, 0, 1):
            x = cx + i * s * 0.036 * scale
            d.line([(x, cy + ry * 0.55), (x, cy + ry * 0.55 + jaw_h)],
                   fill=(13, 13, 15, 255), width=max(1, round(s * 0.010 * scale)))

    eye_r = s * (0.048 if not eyes_only else 0.060) * scale
    for dx in (-s * 0.072 * scale, s * 0.072 * scale):
        d.ellipse([cx + dx - eye_r, cy - eye_r * 0.85,
                   cx + dx + eye_r, cy + eye_r * 1.25], fill=(13, 13, 15, 255))

    if detail and not eyes_only:
        d.polygon([(cx, cy + s * 0.028 * scale), (cx - s * 0.022 * scale, cy + s * 0.068 * scale),
                   (cx + s * 0.022 * scale, cy + s * 0.068 * scale)], fill=(13, 13, 15, 255))


def _draw_tiny(d: ImageDraw.ImageDraw, s: float) -> None:
    """16/24 px: a mark that survives being 16 pixels wide.

    Rule of thumb from real Windows shell icons: at ≤24 px a shape needs
    roughly 1 px of stroke and no more than three visual elements. So: dark
    tile, one big skull, two eyes. The shield outline is dropped — it turns
    into noise at this size.
    """
    _tile(d, s, radius=0.14)

    # skull mass: circle + short jaw, filling ~72% of the tile
    cx, cy = s / 2, s * 0.43
    r = s * 0.335
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(238, 238, 246, 255))
    jaw_w = r * 0.62
    jaw_top = cy + r * 0.45
    d.rounded_rectangle([cx - jaw_w, jaw_top, cx + jaw_w, s * 0.90],
                        radius=max(1, int(s * 0.05)), fill=(238, 238, 246, 255))

    # eyes: large, wide apart, and *flattened* upward so white survives below
    eye_r = s * 0.105
    for dx in (-s * 0.145, s * 0.145):
        d.ellipse([cx + dx - eye_r, cy - eye_r * 0.55,
                   cx + dx + eye_r, cy + eye_r * 0.95], fill=(13, 13, 15, 255))


def _draw_small(d: ImageDraw.ImageDraw, s: float) -> None:
    """32 px: the tiny mark plus the red shield rim, which reads at 32 px."""
    _tile(d, s, radius=0.16)
    m = s * 0.075
    shield = [(m, s * 0.10), (s - m, s * 0.10), (s - m, s * 0.62),
              (s / 2, s - m * 0.4), (m, s * 0.62)]
    d.polygon(shield, fill=(24, 24, 34, 255))
    d.line(shield + [shield[0]], fill=(230, 57, 70, 255),
           width=max(2, int(s * 0.048)))

    cx, cy = s / 2, s * 0.40
    r = s * 0.225
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(238, 238, 246, 255))
    jaw_w = r * 0.62
    d.rounded_rectangle([cx - jaw_w, cy + r * 0.4, cx + jaw_w, s * 0.80],
                        radius=max(1, int(s * 0.03)), fill=(238, 238, 246, 255))
    eye_r = s * 0.072
    for dx in (-s * 0.098, s * 0.098):
        d.ellipse([cx + dx - eye_r, cy - eye_r * 0.5,
                   cx + dx + eye_r, cy + eye_r * 1.0], fill=(13, 13, 15, 255))


def draw_icon(size: int) -> Image.Image:
    """
    Render one icon size, drawn *for* that size rather than downscaled.

    Windows reads 16 and 24 px in the taskbar, 32 px in Alt-Tab and small
    Explorer views, and 256 px in the large-icon/Store views. A single
    detailed drawing shrunk to 16 px becomes an unreadable smudge, so the
    small entries are simplified on purpose.
    """
    s = size * 4                                   # supersample 4×
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    if size <= 24:
        _draw_tiny(d, s)
    elif size <= 32:
        _draw_small(d, s)
    else:
        # ── full emblem (48 px and up) ─────────────────────────────
        _tile(d, s)
        m = s * 0.13
        shield = [(m, s * 0.20), (s - m, s * 0.20), (s - m, s * 0.58),
                  (s / 2, s - m * 0.7), (m, s * 0.58)]
        d.polygon(shield, fill=(26, 26, 38, 255), outline=(230, 57, 70, 255))
        d.line(shield + [shield[0]], fill=(230, 57, 70, 255),
               width=max(2, int(s * 0.022)))
        _skull(d, s, s / 2, s * 0.40, scale=1.0, detail=True)

    return img.resize((size, size), Image.LANCZOS)


def main() -> int:
    ASSETS.mkdir(parents=True, exist_ok=True)
    images = [draw_icon(n) for n in SIZES]
    ico = ASSETS / "devil_purge.ico"
    # Pillow only embeds a provided image whose size *exactly* matches an ICO
    # entry; everything else is downscaled from the 256 px art — which is
    # exactly the blurry 16 px icon we are trying to avoid. So hand over every
    # rendered size explicitly.
    images[-1].save(ico, format="ICO", sizes=[(n, n) for n in SIZES],
                    append_images=images[:-1])
    images[-1].save(ASSETS / "devil_purge.png")
    print(f"wrote {ico} ({len(SIZES)} sizes) and devil_purge.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
