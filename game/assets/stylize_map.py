"""Stylize reference-map.png into a palette-matched NYC map for the game.

Downscales the reference and quantizes every pixel to a map-appropriate subset
of the game's sprite palette (game/assets/generate_sprites.py), so the map reads
as the same pixel-art world as the food/truck sprites.

Run:  py -3.12 game/assets/stylize_map.py
Input:  reference-map.png  (repo root; the artist reference, not committed)
Output: game/assets/images/map/nyc_map.png  (committed; the runtime asset)
"""
from pathlib import Path

import numpy as np
from PIL import Image

TARGET_W = 1400  # world width in px; keeps chunky pixels + good pan/zoom detail

# A map-appropriate subset of the game's 44-color sprite palette (hex from
# generate_sprites.py). Enough to read as NYC (water / parks / pavement /
# brownstone / roads) while staying inside the game's cohesive palette.
MAP_PALETTE = [
    "#241820", "#2b2f45", "#3d2b33",           # outline / deep water / dark
    "#274b7a", "#3a86c8", "#6fb4e6",           # water blues
    "#2f6b2c", "#4fa845", "#7dcb70",           # park greens
    "#565b66", "#7c8494", "#8a8f99", "#aeb6c2", "#c4c9d2",  # grays (pavement/buildings)
    "#d8c299", "#f0e0bd", "#fbf3e0",           # light roads / cream
    "#5c3a19", "#8a5a2b", "#b17d43", "#e2a75a", "#b97a30",  # brownstone / tan
    "#f3ca8c",                                  # sand
]


def _hex(h):
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def main():
    root = Path(__file__).resolve().parents[2]
    src = root / "reference-map.png"
    if not src.exists():
        raise SystemExit(f"missing {src} (the artist reference)")

    img = Image.open(src).convert("RGB")
    w, h = img.size
    tw = TARGET_W
    th = round(h * tw / w)
    img = img.resize((tw, th), Image.LANCZOS)

    arr = np.asarray(img, dtype=np.int32)           # (H, W, 3)
    pal = np.array([_hex(c) for c in MAP_PALETTE], dtype=np.int32)  # (P, 3)
    # nearest palette color per pixel (squared euclidean, vectorized)
    d = ((arr[:, :, None, :] - pal[None, None, :, :]) ** 2).sum(axis=3)  # (H,W,P)
    idx = d.argmin(axis=2)                          # (H, W)
    out = pal[idx].astype(np.uint8)

    dst = root / "game" / "assets" / "images" / "map" / "nyc_map.png"
    dst.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(out, "RGB").save(dst)
    print(f"wrote {dst}  ({tw}x{th}, {len(MAP_PALETTE)} colors)")


if __name__ == "__main__":
    main()
