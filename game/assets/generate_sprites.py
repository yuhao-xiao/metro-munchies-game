"""Asset generator for the food-truck simulator.

Builds every sprite deterministically from the pixel-art canvas primitives in
`pixelart_mcp.canvas` (the same op-by-op engine the pixelart MCP wraps) so the
whole set shares one palette and is fully reproducible — re-run to regenerate.
Not a text-to-image model: each sprite is drawn from explicit rect/line/fill ops.

Run from the repo root:  python game/assets/generate_sprites.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from pixelart_mcp.canvas import PixelCanvas, parse_color  # noqa: E402

IMAGES = REPO_ROOT / "game" / "assets" / "images"

# ---------------------------------------------------------------------------
# Shared palette — one cohesive "foody" set reused across every sprite.
# ---------------------------------------------------------------------------
OUTLINE = "#241820"
DARK = "#3d2b33"
NIGHT = "#2b2f45"

WHITE = "#fbf3e0"
CREAM = "#f0e0bd"
CREAM_D = "#d8c299"

BUN = "#e2a75a"
BUN_L = "#f3ca8c"
BUN_D = "#b97a30"

PATTY = "#7c4326"
PATTY_D = "#552812"
PATTY_L = "#9c5a34"

CHEESE = "#f5b83c"
YELLOW = "#ffd94d"
YELLOW_D = "#e0a11e"
GOLD = "#f0a830"

RED = "#d23a2c"
RED_L = "#ea6151"
RED_D = "#9e2117"

GREEN = "#4fa845"
GREEN_L = "#7dcb70"
GREEN_D = "#2f6b2c"

BROWN = "#8a5a2b"
BROWN_L = "#b17d43"
BROWN_D = "#5c3a19"

GRAY = "#8a8f99"
GRAY_D = "#565b66"
GRAY_L = "#c4c9d2"
STEEL = "#aeb6c2"
STEEL_D = "#7c8494"

BLUE = "#3a86c8"
BLUE_L = "#6fb4e6"
BLUE_D = "#274b7a"

SKIN = "#e8b088"
SKIN_D = "#c78a5e"
SKIN_L = "#f6cda6"

PINK = "#e58fa0"
PURPLE = "#8e5ea8"
PURPLE_D = "#5e3a73"
ORANGE = "#e8792f"
ORANGE_L = "#f59a52"
COFFEE = "#5a3826"
COFFEE_L = "#7c4a30"
TEAL = "#3fb0a0"

PALETTE = [
    OUTLINE, DARK, NIGHT, WHITE, CREAM, CREAM_D, BUN, BUN_L, BUN_D,
    PATTY, PATTY_D, PATTY_L, CHEESE, YELLOW, YELLOW_D, GOLD, RED, RED_L,
    RED_D, GREEN, GREEN_L, GREEN_D, BROWN, BROWN_L, BROWN_D, GRAY, GRAY_D,
    GRAY_L, STEEL, STEEL_D, BLUE, BLUE_L, BLUE_D, SKIN, SKIN_D, SKIN_L,
    PINK, PURPLE, PURPLE_D, ORANGE, ORANGE_L, COFFEE, COFFEE_L, TEAL,
]


# ---------------------------------------------------------------------------
# Resolution & drawing helpers
#
# Sprites are authored on a grid S× finer than the legacy sizes: curves and
# edges rasterize smoothly instead of blocky, and there is room for real
# detail. Every *public* helper (px/disc/ellipse/rect/line/…) takes base-grid
# coordinates and scales them by S internally, so builder code still reads at
# the original 1× scale while output is S× higher-res. To place detail finer
# than the base grid, draw with the native-grid f*-helpers (fpx/frect/fline/
# fdisc/fellipse) which take true canvas coordinates and do not scale.
# ---------------------------------------------------------------------------
S = 2


def new_canvas(w: int, h: int) -> PixelCanvas:
    c = PixelCanvas(w * S, h * S, "#00000000")
    c.palette.set_palette(PALETTE)
    return c


def shade(color: str, f: float) -> str:
    """Opaque lighter (f>1) / darker (f<1) tint of `color`, same hue.

    The canvas is indexed and does NOT alpha-blend, so volumetric shading must
    use real opaque tones — never a translucent overlay. Derived tints keep the
    base hue, so they read as cohesive with the master palette.
    """
    r, g, b, a = parse_color(color)
    lit = tuple(max(0, min(255, int(v * f))) for v in (r, g, b))
    return f"#{lit[0]:02x}{lit[1]:02x}{lit[2]:02x}{a:02x}"


def _raw_px(c: PixelCanvas, x, y, color: str) -> None:
    if 0 <= x < c.width and 0 <= y < c.height:
        c.set_pixel(int(x), int(y), color)


def fpx(c: PixelCanvas, x, y, color: str) -> None:
    """Set one native-grid pixel — detail finer than the base grid."""
    _raw_px(c, x, y, color)


def px(c: PixelCanvas, x, y, color: str) -> None:
    """A base-grid 'pixel': an S×S block, so legacy dots keep their weight."""
    bx, by = int(x) * S, int(y) * S
    for dy in range(S):
        for dx in range(S):
            _raw_px(c, bx + dx, by + dy, color)


def fdisc(c: PixelCanvas, cx: float, cy: float, r: float, color: str) -> None:
    r2 = r * r
    for y in range(int(cy - r), int(cy + r) + 1):
        for x in range(int(cx - r), int(cx + r) + 1):
            if (x - cx) ** 2 + (y - cy) ** 2 <= r2:
                _raw_px(c, x, y, color)


def disc(c: PixelCanvas, cx: float, cy: float, r: float, color: str) -> None:
    fdisc(c, cx * S, cy * S, r * S, color)


def disc_o(c: PixelCanvas, cx: float, cy: float, r: float, fill: str, outline: str) -> None:
    disc(c, cx, cy, r, outline)
    disc(c, cx, cy, r - 1, fill)


def fellipse(c: PixelCanvas, cx: float, cy: float, rx: float, ry: float, color: str) -> None:
    for y in range(int(cy - ry), int(cy + ry) + 1):
        for x in range(int(cx - rx), int(cx + rx) + 1):
            if ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1.0:
                _raw_px(c, x, y, color)


def ellipse(c: PixelCanvas, cx: float, cy: float, rx: float, ry: float, color: str) -> None:
    fellipse(c, cx * S, cy * S, rx * S, ry * S, color)


def frect(c: PixelCanvas, x, y, w, h, color: str, fill: bool = True) -> None:
    c.fill_rect(int(x), int(y), int(w), int(h), color, fill=fill)


def rect(c: PixelCanvas, x: int, y: int, w: int, h: int, color: str, fill: bool = True) -> None:
    frect(c, x * S, y * S, w * S, h * S, color, fill=fill)


def fline(c: PixelCanvas, x0, y0, x1, y1, color: str) -> None:
    c.draw_line(int(x0), int(y0), int(x1), int(y1), color)


def line(c: PixelCanvas, x0: int, y0: int, x1: int, y1: int, color: str) -> None:
    fline(c, x0 * S, y0 * S, x1 * S, y1 * S, color)


def save(c: PixelCanvas, category: str, name: str) -> None:
    d = IMAGES / category
    d.mkdir(parents=True, exist_ok=True)
    c.export_png(d / f"{name}.png")


def rounded_rect(c, x, y, w, h, color, outline=None):
    """Filled rect with the 4 corner pixels knocked out for a soft look."""
    rect(c, x, y, w, h, color)
    for cx, cy in ((x, y), (x + w - 1, y), (x, y + h - 1), (x + w - 1, y + h - 1)):
        px(c, cx, cy, "#00000000")
    if outline:
        rect(c, x, y, w, h, outline, fill=False)
        for cx, cy in ((x, y), (x + w - 1, y), (x, y + h - 1), (x + w - 1, y + h - 1)):
            px(c, cx, cy, "#00000000")


def tri(c, x0, y0, x1, y1, x2, y2, color):
    polyfill(c, [(x0, y0), (x1, y1), (x2, y2)], color)


def polyfill(c, pts, color):
    """Even-odd scanline polygon fill (base-grid points, scaled to native)."""
    pts = [(x * S, y * S) for x, y in pts]
    ys = [p[1] for p in pts]
    n = len(pts)
    for y in range(int(min(ys)), int(max(ys)) + 1):
        xs = []
        for i in range(n):
            ax, ay = pts[i]
            bx, by = pts[(i + 1) % n]
            if (ay <= y < by) or (by <= y < ay):
                xs.append(ax + (bx - ax) * (y - ay) / (by - ay))
        xs.sort()
        for j in range(0, len(xs) - 1, 2):
            fline(c, int(round(xs[j])), y, int(round(xs[j + 1])), y, color)


def half_disc(c, cx, cy, r, color, down=True):
    cx, cy, r = cx * S, cy * S, r * S
    r2 = r * r
    ys = range(cy, cy + r + 1) if down else range(cy - r, cy + 1)
    for y in ys:
        for x in range(int(cx - r), int(cx + r) + 1):
            if (x - cx) ** 2 + (y - cy) ** 2 <= r2:
                _raw_px(c, x, y, color)


def star_points(cx, cy, ro, ri, n=5, rot=-math.pi / 2):
    pts = []
    for i in range(2 * n):
        r = ro if i % 2 == 0 else ri
        a = rot + i * math.pi / n
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


# ===========================================================================
# INGREDIENTS (32x32)
# ===========================================================================
def ing_bun(c):
    ellipse(c, 16, 15, 11, 8, BUN_D)
    ellipse(c, 16, 14, 10, 7, BUN)
    ellipse(c, 14, 12, 5, 3, BUN_L)
    for sx in (10, 15, 20):
        px(c, sx, 11, WHITE)
    rect(c, 6, 20, 20, 3, BUN_D)


def ing_patty(c):
    ellipse(c, 16, 17, 11, 6, PATTY_D)
    ellipse(c, 16, 16, 10, 5, PATTY)
    ellipse(c, 14, 15, 5, 2, PATTY_L)
    for x, y in ((11, 17), (20, 18), (16, 19)):
        px(c, x, y, PATTY_D)


def ing_sausage(c):
    rounded_rect(c, 5, 12, 22, 9, RED_D)
    rounded_rect(c, 5, 11, 22, 8, RED)
    rounded_rect(c, 6, 12, 20, 3, RED_L)
    for x in (7, 24):
        ellipse(c, x, 15, 2, 5, RED_D)


def ing_cheese(c):
    # triangular slice
    for i in range(18):
        line(c, 7, 8 + i, 7 + i, 8 + i, CHEESE)
    line(c, 7, 8, 24, 25, YELLOW_D)
    line(c, 7, 8, 7, 25, YELLOW_D)
    line(c, 7, 25, 24, 25, YELLOW_D)
    for hx, hy in ((11, 14), (14, 20), (10, 21)):
        px(c, hx, hy, YELLOW)


def ing_lettuce(c):
    disc(c, 16, 17, 9, GREEN_D)
    disc(c, 16, 16, 8, GREEN)
    for dx, dy in ((11, 12), (20, 13), (16, 11), (13, 20), (21, 19)):
        disc(c, dx, dy, 3, GREEN_L)
    disc(c, 16, 16, 3, GREEN_L)


def ing_tomato(c):
    disc_o(c, 16, 18, 9, RED, RED_D)
    disc(c, 13, 15, 3, RED_L)
    # green calyx
    for a in range(-2, 3):
        px(c, 16 + a, 10, GREEN_D)
    line(c, 16, 8, 16, 11, GREEN)
    line(c, 13, 10, 19, 10, GREEN)


def ing_onion(c):
    disc_o(c, 16, 17, 9, "#efe4f2", PURPLE)
    disc(c, 16, 17, 6, "#e2d0ea")
    disc(c, 16, 17, 3, "#efe4f2")
    line(c, 16, 8, 16, 11, GREEN)
    line(c, 14, 9, 18, 9, GREEN)


def ing_potato(c):
    ellipse(c, 16, 17, 10, 7, BROWN_D)
    ellipse(c, 16, 16, 9, 6, BROWN_L)
    for x, y in ((11, 14), (20, 18), (15, 20), (18, 13)):
        px(c, x, y, BROWN_D)


def ing_tortilla(c):
    disc_o(c, 16, 16, 11, CREAM, CREAM_D)
    for x, y in ((11, 12), (20, 13), (14, 20), (21, 19), (12, 19)):
        px(c, x, y, CREAM_D)


def ing_beans(c):
    for bx, by in ((11, 14), (18, 13), (14, 19), (20, 19), (16, 16)):
        ellipse(c, bx, by, 3, 2, BROWN_D)
        ellipse(c, bx, by, 2, 1, BROWN)
        px(c, bx - 1, by, BROWN_L)


def ing_coffee_beans(c):
    for bx, by in ((12, 13), (19, 14), (14, 20), (21, 20)):
        ellipse(c, bx, by, 3, 4, COFFEE)
        line(c, bx, by - 3, bx, by + 3, COFFEE_L)
    ellipse(c, 16, 16, 3, 4, COFFEE)
    line(c, 16, 13, 16, 19, COFFEE_L)


def ing_milk(c):
    rect(c, 10, 8, 12, 18, WHITE)
    rect(c, 10, 8, 12, 18, GRAY, fill=False)
    # gable top
    line(c, 10, 8, 16, 4, GRAY_L)
    line(c, 22, 8, 16, 4, GRAY_L)
    rect(c, 11, 9, 10, 4, WHITE)
    rect(c, 12, 14, 8, 8, BLUE_L)
    for i in range(3):
        line(c, 13, 16 + i * 2, 19, 16 + i * 2, WHITE)


def ing_cup(c):
    # to-go cup
    line(c, 11, 10, 13, 26, GRAY_D)
    line(c, 21, 10, 19, 26, GRAY_D)
    rect(c, 11, 10, 11, 3, GRAY_L)
    for y in range(13, 26):
        w = 11 - (y - 13) // 4
        rect(c, 11 + (y - 13) // 8, y, w, 1, WHITE)
    rect(c, 13, 15, 6, 5, RED)
    px(c, 16, 8, "#00000000")


def ing_noodles_raw(c):
    rect(c, 8, 10, 16, 13, YELLOW_D)
    for y in range(11, 23, 2):
        line(c, 9, y, 22, y, YELLOW)
    rect(c, 8, 10, 16, 13, BROWN_D, fill=False)


def ing_flour(c):
    rect(c, 9, 9, 14, 17, CREAM)
    rect(c, 9, 9, 14, 17, CREAM_D, fill=False)
    rect(c, 12, 13, 8, 8, WHITE)
    line(c, 9, 9, 16, 6, CREAM_D)
    line(c, 23, 9, 16, 6, CREAM_D)
    rect(c, 13, 15, 6, 4, BROWN_L)


def ing_egg(c):
    ellipse(c, 16, 17, 8, 9, WHITE)
    ellipse(c, 16, 17, 8, 9, CREAM_D)
    ellipse(c, 16, 16, 7, 8, WHITE)
    disc(c, 16, 18, 4, YELLOW_D)
    disc(c, 16, 18, 3, YELLOW)
    px(c, 14, 16, WHITE)


def ing_chicken(c):
    # drumstick
    ellipse(c, 14, 13, 7, 6, BUN)
    ellipse(c, 14, 13, 6, 5, BUN_L)
    rect(c, 17, 16, 3, 8, WHITE)
    line(c, 18, 24, 15, 27, WHITE)
    line(c, 19, 24, 22, 27, WHITE)
    px(c, 12, 11, WHITE)


def ing_fish(c):
    ellipse(c, 15, 16, 9, 5, STEEL)
    ellipse(c, 15, 16, 8, 4, STEEL_D)
    # tail
    line(c, 24, 12, 27, 9, STEEL)
    line(c, 24, 20, 27, 23, STEEL)
    line(c, 24, 16, 27, 9, STEEL_D)
    line(c, 24, 16, 27, 23, STEEL_D)
    px(c, 9, 15, OUTLINE)
    line(c, 12, 11, 16, 13, GRAY_L)


def ing_rice(c):
    disc(c, 16, 19, 9, WHITE)
    disc(c, 16, 19, 9, CREAM_D)
    disc(c, 16, 18, 8, WHITE)
    for x, y in ((12, 16), (18, 15), (15, 20), (20, 19), (13, 21)):
        px(c, x, y, CREAM_D)


def ing_sugar(c):
    for bx, by in ((10, 14), (17, 14), (13, 20), (20, 20)):
        rect(c, bx, by, 6, 6, WHITE)
        rect(c, bx, by, 6, 6, BLUE_L, fill=False)
        px(c, bx + 1, by + 1, "#ffffff")


def ing_ice(c):
    for bx, by in ((9, 12), (17, 10), (13, 18), (19, 18)):
        rounded_rect(c, bx, by, 8, 8, BLUE_L)
        rect(c, bx + 1, by + 1, 3, 3, "#d6f0ff")
    rect(c, 0, 0, 1, 1, "#00000000")


def ing_pepper(c):
    disc(c, 14, 18, 6, GREEN_D)
    disc(c, 20, 18, 5, GREEN_D)
    disc(c, 14, 17, 5, GREEN)
    disc(c, 20, 17, 4, GREEN_L)
    line(c, 16, 8, 16, 12, GREEN_D)
    px(c, 16, 7, BROWN)


def ing_pumpkin(c):
    ellipse(c, 16, 18, 11, 8, ORANGE)
    ellipse(c, 16, 18, 11, 8, RED_D)
    ellipse(c, 16, 18, 10, 7, ORANGE)
    for lx in (11, 16, 21):
        line(c, lx, 12, lx, 24, ORANGE_L if lx == 16 else RED_D)
    rect(c, 15, 8, 3, 4, GREEN_D)


def ing_berries(c):
    for bx, by in ((13, 14), (20, 15), (16, 20), (11, 20), (22, 21)):
        disc_o(c, bx, by, 3, PURPLE, PURPLE_D)
        px(c, bx - 1, by - 1, PINK)
    line(c, 16, 10, 20, 13, GREEN_D)


INGREDIENTS = {
    "bun": ing_bun, "patty": ing_patty, "sausage": ing_sausage, "cheese": ing_cheese, "lettuce": ing_lettuce,
    "tomato": ing_tomato, "onion": ing_onion, "potato": ing_potato, "tortilla": ing_tortilla,
    "beans": ing_beans, "coffee_beans": ing_coffee_beans, "milk": ing_milk, "cup": ing_cup,
    "noodles_raw": ing_noodles_raw, "flour": ing_flour, "egg": ing_egg, "chicken": ing_chicken,
    "fish": ing_fish, "rice": ing_rice, "sugar": ing_sugar, "ice": ing_ice,
    "pepper": ing_pepper, "pumpkin": ing_pumpkin, "berries": ing_berries,
}


# ===========================================================================
# FOOD / DISHES (32x32)
# ===========================================================================
def food_burger(c):
    ellipse(c, 16, 11, 11, 6, BUN_D)
    ellipse(c, 16, 10, 10, 5, BUN)
    ellipse(c, 15, 8, 5, 2, BUN_L)
    for sx in (11, 16, 21):
        px(c, sx, 8, WHITE)
    rect(c, 5, 15, 22, 2, GREEN)
    for x in range(6, 27, 3):
        px(c, x, 17, GREEN_L)
    rect(c, 6, 17, 20, 2, CHEESE)
    for x in (9, 16, 22):
        px(c, x, 19, CHEESE)
    rounded_rect(c, 6, 19, 20, 4, PATTY)
    ellipse(c, 16, 25, 11, 3, BUN_D)
    ellipse(c, 16, 24, 10, 2, BUN)


def food_cheeseburger(c):
    ellipse(c, 16, 11, 11, 6, BUN_D)
    ellipse(c, 16, 10, 10, 5, BUN)
    for sx in (11, 16, 21):
        px(c, sx, 8, WHITE)
    # big cheese slice with drips
    polyfill(c, [(5, 15), (27, 15), (27, 18), (22, 22), (16, 18), (10, 22), (5, 18)], CHEESE)
    rect(c, 5, 15, 22, 2, YELLOW)
    rounded_rect(c, 6, 19, 20, 4, PATTY)
    ellipse(c, 16, 25, 11, 3, BUN_D)
    ellipse(c, 16, 24, 10, 2, BUN)


def food_hotdog(c):
    rounded_rect(c, 3, 16, 26, 8, BUN_D)
    rounded_rect(c, 3, 15, 26, 7, BUN)
    ellipse(c, 16, 15, 12, 3, RED_D)
    ellipse(c, 16, 14, 11, 2, RED_L)
    pts = [(6, 14), (9, 12), (12, 14), (15, 12), (18, 14), (21, 12), (24, 14)]
    for i in range(len(pts) - 1):
        line(c, *pts[i], *pts[i + 1], YELLOW)


def food_fries(c):
    for fx in range(9, 23, 3):
        rect(c, fx, 6, 2, 14, YELLOW)
        px(c, fx, 6, YELLOW_D)
        px(c, fx + 1, 12, GOLD)
    polyfill(c, [(7, 16), (25, 16), (23, 28), (9, 28)], RED)
    polyfill(c, [(7, 16), (25, 16), (24, 20), (8, 20)], RED_L)
    for sx in (12, 16, 20):
        rect(c, sx, 18, 2, 9, WHITE)


def food_taco(c):
    half_disc(c, 16, 15, 12, YELLOW_D, down=True)
    half_disc(c, 16, 15, 11, YELLOW, down=True)
    rect(c, 6, 12, 20, 3, GREEN)
    for x in range(7, 25, 3):
        px(c, x, 11, RED)
    for x in range(8, 24, 4):
        px(c, x, 14, PATTY)
    px(c, 12, 13, CHEESE)
    px(c, 19, 13, CHEESE)


def food_burrito(c):
    rounded_rect(c, 10, 6, 12, 22, CREAM)
    rect(c, 10, 6, 12, 22, CREAM_D, fill=False)
    rect(c, 10, 6, 12, 5, GRAY_L)
    line(c, 10, 17, 21, 17, CREAM_D)
    line(c, 16, 11, 16, 27, CREAM_D)
    rect(c, 12, 24, 8, 3, RED_L)
    px(c, 14, 26, GREEN)
    px(c, 18, 26, CHEESE)


def food_nachos(c):
    ellipse(c, 16, 24, 13, 4, STEEL_D)
    ellipse(c, 16, 23, 12, 3, STEEL)
    for ax, ay, bx, by, cx2, cy2 in [
        (7, 21, 12, 9, 15, 21), (13, 20, 18, 8, 22, 20), (18, 22, 23, 11, 27, 22)
    ]:
        tri(c, ax, ay, bx, by, cx2, cy2, YELLOW)
        line(c, bx, by, cx2, cy2, YELLOW_D)
    for x in (11, 16, 21):
        px(c, x, 15, GOLD)
    px(c, 14, 13, GREEN)
    px(c, 19, 14, GREEN)
    px(c, 16, 18, RED)


def food_coffee(c):
    ellipse(c, 16, 26, 11, 3, GRAY_L)
    rounded_rect(c, 8, 13, 14, 12, WHITE)
    rect(c, 8, 13, 14, 12, GRAY, fill=False)
    ellipse(c, 15, 15, 6, 2, COFFEE)
    rect(c, 22, 16, 3, 5, WHITE)
    px(c, 25, 17, GRAY)
    px(c, 25, 19, GRAY)
    px(c, 24, 21, GRAY)
    line(c, 13, 8, 13, 12, GRAY_L)
    line(c, 17, 7, 17, 12, GRAY_L)


def food_latte(c):
    ellipse(c, 16, 27, 10, 2, GRAY_L)
    rounded_rect(c, 9, 11, 14, 15, WHITE)
    rect(c, 9, 11, 14, 15, CREAM_D, fill=False)
    ellipse(c, 16, 13, 6, 2, CREAM)
    line(c, 16, 12, 16, 16, BROWN_L)
    for dy in (13, 14, 15):
        px(c, 14, dy, BROWN_L)
        px(c, 18, dy, BROWN_L)
    rect(c, 23, 15, 3, 5, WHITE)
    px(c, 26, 16, CREAM_D)


def food_iced_coffee(c):
    rounded_rect(c, 10, 9, 12, 18, COFFEE_L)
    rect(c, 10, 9, 12, 18, GRAY_L, fill=False)
    for bx, by in ((11, 11), (16, 14), (12, 18), (17, 20)):
        rect(c, bx, by, 4, 4, BLUE_L)
        px(c, bx + 1, by + 1, "#d6f0ff")
    line(c, 20, 5, 18, 26, RED)
    line(c, 21, 5, 19, 26, WHITE)


def food_ramen(c):
    half_disc(c, 16, 16, 13, RED_D, down=True)
    half_disc(c, 16, 16, 12, RED, down=True)
    rect(c, 3, 15, 26, 2, CREAM)
    ellipse(c, 16, 17, 11, 3, GOLD)
    for x in range(8, 24, 2):
        px(c, x, 16, YELLOW)
    disc(c, 11, 16, 3, WHITE)
    disc(c, 11, 16, 2, YELLOW)
    for x in (18, 20, 22):
        px(c, x, 15, GREEN)
    disc(c, 21, 17, 2, WHITE)
    px(c, 21, 17, PINK)


def food_noodles(c):
    rect(c, 9, 12, 14, 14, WHITE)
    rect(c, 9, 12, 14, 14, RED, fill=False)
    rect(c, 9, 12, 14, 3, RED_L)
    for x in range(10, 22, 2):
        line(c, x, 9, x + 1, 13, YELLOW)
    line(c, 14, 3, 18, 14, BROWN_D)
    line(c, 17, 3, 20, 14, BROWN_D)


def food_dumplings(c):
    ellipse(c, 16, 23, 13, 4, GRAY_L)
    for bx, by in ((11, 19), (21, 19), (16, 21)):
        half_disc(c, bx, by, 5, CREAM, down=False)
        rect(c, bx - 5, by, 11, 1, CREAM)
        for pxx in range(bx - 3, bx + 4, 2):
            px(c, pxx, by - 4, CREAM_D)
        px(c, bx, by - 2, BUN_L)


def food_ice_cream(c):
    tri(c, 11, 16, 21, 16, 16, 29, BUN)
    for dy in (18, 21, 24):
        line(c, 13, dy, 19, dy, BUN_D)
    for dx in (13, 16, 19):
        line(c, dx, 16, dx, 27, BUN_D)
    disc_o(c, 16, 12, 6, PINK, RED_D)
    disc(c, 13, 9, 3, WHITE)
    disc(c, 16, 6, 2, RED)
    px(c, 17, 4, GREEN)


def food_donut(c):
    disc(c, 16, 17, 11, BUN_D)
    disc(c, 16, 16, 10, BUN)
    disc(c, 16, 15, 10, PINK)
    for sx, sy, col in [(11, 12, YELLOW), (20, 13, BLUE_L), (16, 9, WHITE),
                        (22, 18, GREEN_L), (10, 18, RED_L), (18, 20, YELLOW)]:
        px(c, sx, sy, col)
    disc(c, 16, 17, 4, "#00000000")


def food_smoothie(c):
    rounded_rect(c, 10, 12, 12, 15, PINK)
    rect(c, 10, 12, 12, 15, RED_D, fill=False)
    half_disc(c, 16, 12, 7, GRAY_L, down=False)
    rect(c, 9, 11, 14, 1, GRAY_L)
    line(c, 19, 4, 18, 24, GREEN_L)
    px(c, 13, 18, PURPLE)
    px(c, 18, 20, PURPLE)
    px(c, 15, 22, RED_L)


def food_pizza_slice(c):
    tri(c, 8, 9, 24, 9, 16, 28, GOLD)
    rect(c, 6, 6, 20, 4, BUN)
    rect(c, 6, 6, 20, 4, BUN_D, fill=False)
    for bx, by in ((13, 14), (19, 14), (16, 20)):
        disc(c, bx, by, 2, RED)
    line(c, 8, 9, 16, 28, YELLOW_D)
    line(c, 24, 9, 16, 28, YELLOW_D)


def food_sandwich(c):
    ellipse(c, 16, 11, 11, 4, BUN)
    rect(c, 5, 11, 22, 3, BUN)
    rect(c, 5, 14, 22, 2, GREEN)
    for x in range(6, 27, 4):
        px(c, x, 15, GREEN_L)
    rect(c, 5, 16, 22, 2, RED_L)
    rect(c, 5, 18, 22, 2, CHEESE)
    rect(c, 5, 20, 22, 2, PATTY_L)
    rect(c, 5, 22, 22, 3, BUN)
    ellipse(c, 16, 25, 11, 2, BUN_D)


def food_salad(c):
    half_disc(c, 16, 17, 12, WHITE, down=True)
    half_disc(c, 16, 17, 11, GRAY_L, down=True)
    rect(c, 5, 16, 22, 2, WHITE)
    for bx, by in ((11, 14), (16, 12), (21, 14), (13, 16), (19, 16)):
        disc(c, bx, by, 4, GREEN)
        disc(c, bx, by, 3, GREEN_L)
    disc(c, 14, 14, 2, RED)
    disc(c, 20, 15, 2, RED_L)
    disc(c, 17, 15, 2, ORANGE)


def food_wrap(c):
    rounded_rect(c, 9, 7, 11, 20, CREAM)
    rect(c, 9, 7, 11, 20, CREAM_D, fill=False)
    tri(c, 9, 7, 20, 7, 20, 16, CREAM_D)
    for sx, sy, col in [(12, 10, GREEN), (16, 12, RED_L), (13, 14, CHEESE)]:
        disc(c, sx, sy, 2, col)
    rect(c, 9, 23, 11, 4, GRAY_L)
    line(c, 14, 7, 14, 27, CREAM_D)


FOOD = {
    "burger": food_burger, "cheeseburger": food_cheeseburger, "hotdog": food_hotdog,
    "fries": food_fries, "taco": food_taco, "burrito": food_burrito, "nachos": food_nachos,
    "coffee": food_coffee, "latte": food_latte, "iced_coffee": food_iced_coffee,
    "ramen": food_ramen, "noodles": food_noodles, "dumplings": food_dumplings,
    "ice_cream": food_ice_cream, "donut": food_donut, "smoothie": food_smoothie,
    "pizza_slice": food_pizza_slice, "sandwich": food_sandwich, "salad": food_salad,
    "wrap": food_wrap,
}


# ===========================================================================
# SUPPLY-CHAIN OBJECTS (32x32)
# ===========================================================================
def sup_wooden_crate(c):
    rect(c, 5, 8, 22, 18, BROWN)
    for y in (11, 15, 19, 23):
        line(c, 6, y, 26, y, BROWN_D)
    for x in (5, 15, 26):
        line(c, x, 8, x, 25, BROWN_D)
    line(c, 6, 9, 26, 24, BROWN_L)
    line(c, 26, 9, 6, 24, BROWN_L)
    rect(c, 5, 8, 22, 18, OUTLINE, fill=False)


def sup_produce_crate(c):
    disc(c, 9, 11, 3, RED)
    disc(c, 15, 10, 3, GREEN)
    disc(c, 21, 11, 3, ORANGE)
    disc(c, 12, 12, 2, GREEN_L)
    disc(c, 19, 12, 2, RED_L)
    rect(c, 4, 14, 24, 12, BROWN)
    for x in (10, 16, 22):
        line(c, x, 14, x, 25, BROWN_D)
    line(c, 4, 19, 27, 19, BROWN_D)
    rect(c, 4, 14, 24, 12, OUTLINE, fill=False)


def sup_meat_box(c):
    rect(c, 5, 9, 22, 17, WHITE)
    rect(c, 5, 9, 22, 4, RED)
    line(c, 5, 17, 26, 17, GRAY_L)
    # cut-of-meat emblem (not a red cross)
    ellipse(c, 16, 20, 6, 4, PATTY)
    ellipse(c, 16, 20, 5, 3, PINK)
    px(c, 13, 20, WHITE)
    px(c, 18, 19, RED_L)
    rect(c, 5, 9, 22, 17, GRAY, fill=False)


def sup_drink_pallet(c):
    rect(c, 3, 24, 26, 4, BROWN_D)
    for x in (5, 15, 25):
        rect(c, x, 24, 2, 4, BROWN)
    for bx in (7, 14, 21):
        rect(c, bx, 10, 4, 14, BLUE_L)
        rect(c, bx + 1, 7, 2, 4, BLUE_D)
        rect(c, bx, 15, 4, 3, WHITE)
        px(c, bx, 11, "#bfe4ff")


def sup_grain_sack(c):
    ellipse(c, 16, 20, 10, 8, CREAM_D)
    rect(c, 8, 15, 16, 11, CREAM_D)
    ellipse(c, 16, 20, 9, 7, CREAM)
    rect(c, 11, 8, 10, 7, CREAM_D)
    line(c, 11, 13, 20, 13, BROWN)
    px(c, 13, 9, CREAM)
    px(c, 18, 9, CREAM)
    rect(c, 13, 18, 6, 6, BUN)
    px(c, 16, 21, BROWN_D)


def sup_cardboard_box(c):
    rect(c, 5, 10, 22, 16, CREAM_D)
    line(c, 5, 10, 16, 6, CREAM)
    line(c, 27, 10, 16, 6, CREAM)
    rect(c, 6, 7, 20, 3, CREAM)
    rect(c, 14, 10, 4, 16, BUN_L)
    rect(c, 9, 16, 6, 5, WHITE)
    rect(c, 5, 10, 22, 16, BROWN_D, fill=False)


SUPPLY = {
    "wooden_crate": sup_wooden_crate,
}


# ===========================================================================
# EQUIPMENT (32x32)
# ===========================================================================
def eq_grill(c):
    rect(c, 4, 12, 24, 12, DARK)
    rect(c, 4, 12, 24, 12, OUTLINE, fill=False)
    rect(c, 5, 9, 22, 4, GRAY_D)
    for x in range(7, 26, 3):
        line(c, x, 9, x, 12, GRAY)
    disc(c, 11, 10, 2, PATTY)
    disc(c, 20, 10, 2, PATTY)
    for x in (10, 16, 22):
        px(c, x, 20, ORANGE)
        px(c, x, 21, YELLOW)
    line(c, 7, 24, 7, 28, GRAY_D)
    line(c, 25, 24, 25, 28, GRAY_D)


def eq_fryer(c):
    rect(c, 6, 10, 20, 16, STEEL)
    rect(c, 6, 10, 20, 16, STEEL_D, fill=False)
    rect(c, 8, 12, 16, 10, GOLD)
    for x in range(9, 24, 2):
        line(c, x, 13, x, 20, GRAY_D)
    for x in range(10, 23, 2):
        rect(c, x, 12, 1, 5, YELLOW)
    line(c, 24, 12, 29, 10, GRAY_D)
    line(c, 7, 26, 7, 28, STEEL_D)
    line(c, 25, 26, 25, 28, STEEL_D)


def eq_coffee_machine(c):
    rect(c, 6, 6, 20, 20, STEEL)
    rect(c, 6, 6, 20, 20, STEEL_D, fill=False)
    rect(c, 8, 8, 16, 6, DARK)
    px(c, 10, 10, RED)
    px(c, 13, 10, GREEN)
    px(c, 16, 10, YELLOW)
    rect(c, 13, 16, 6, 3, GRAY_D)
    rect(c, 15, 19, 2, 3, GRAY_D)
    rect(c, 13, 23, 6, 4, WHITE)
    ellipse(c, 16, 23, 3, 1, COFFEE)
    line(c, 23, 15, 25, 22, GRAY_D)


def eq_fridge(c):
    rect(c, 8, 4, 16, 24, STEEL)
    rect(c, 8, 4, 16, 24, STEEL_D, fill=False)
    line(c, 8, 15, 23, 15, STEEL_D)
    rect(c, 20, 7, 2, 5, GRAY_D)
    rect(c, 20, 18, 2, 5, GRAY_D)
    px(c, 10, 6, BLUE_L)
    px(c, 11, 7, BLUE_L)


def eq_register(c):
    rect(c, 5, 14, 22, 12, GRAY_D)
    rect(c, 5, 14, 22, 12, OUTLINE, fill=False)
    rect(c, 7, 6, 14, 9, STEEL)
    rect(c, 9, 8, 10, 5, BLUE_D)
    px(c, 11, 10, GREEN_L)
    px(c, 13, 10, GREEN_L)
    for y in (18, 21):
        for x in range(8, 24, 3):
            px(c, x, y, GRAY_L)
    rect(c, 7, 23, 18, 2, GOLD)


def eq_prep_table(c):
    rect(c, 5, 14, 22, 3, STEEL)
    rect(c, 5, 17, 22, 2, STEEL_D)
    line(c, 7, 19, 7, 27, STEEL_D)
    line(c, 25, 19, 25, 27, STEEL_D)
    line(c, 7, 27, 25, 27, STEEL_D)
    rect(c, 9, 11, 10, 4, BUN_L)
    rect(c, 9, 11, 10, 4, BUN_D, fill=False)
    disc(c, 12, 12, 1, GREEN)
    line(c, 20, 10, 24, 14, GRAY_L)
    rect(c, 23, 13, 3, 2, BROWN_D)


EQUIPMENT = {
    "grill": eq_grill,
    "fridge": eq_fridge, "register": eq_register, "prep_table": eq_prep_table,
}


# ===========================================================================
# TILES (32x32, full-bleed)
# ===========================================================================
def tile_road(c):
    rect(c, 0, 0, 32, 32, GRAY_D)
    for x, y in [(4, 6), (20, 10), (8, 24), (26, 18), (14, 28), (2, 15)]:
        px(c, x, y, GRAY)
    for y in range(2, 32, 10):
        rect(c, 15, y, 2, 6, YELLOW)


def tile_sidewalk(c):
    rect(c, 0, 0, 32, 32, GRAY_L)
    line(c, 0, 16, 31, 16, GRAY_D)
    line(c, 16, 0, 16, 16, GRAY_D)
    line(c, 8, 16, 8, 31, GRAY_D)
    line(c, 24, 16, 24, 31, GRAY_D)
    for x, y in [(5, 5), (22, 9), (12, 22), (27, 26)]:
        px(c, x, y, GRAY)


def tile_grass(c):
    rect(c, 0, 0, 32, 32, GREEN)
    for x, y in [(3, 8), (9, 14), (15, 6), (21, 12), (27, 9), (6, 22),
                 (13, 26), (19, 20), (25, 28), (30, 17), (11, 4), (29, 5)]:
        line(c, x, y, x, y - 3, GREEN_D)
        line(c, x + 1, y, x + 1, y - 2, GREEN_L)


def tile_curb(c):
    rect(c, 0, 0, 32, 14, GRAY_L)
    rect(c, 0, 14, 32, 4, GRAY)
    rect(c, 0, 18, 32, 14, GRAY_D)
    line(c, 0, 14, 31, 14, WHITE)
    for x in range(2, 32, 10):
        rect(c, x, 24, 2, 4, YELLOW)


def tile_plaza(c):
    rect(c, 0, 0, 32, 32, CREAM_D)
    for g in range(0, 33, 8):
        line(c, g, 0, g, 31, BUN_D)
        line(c, 0, g, 31, g, BUN_D)
    for x, y in [(4, 4), (20, 12), (12, 20), (28, 28)]:
        px(c, x, y, CREAM)


def tile_parking(c):
    rect(c, 0, 0, 32, 32, GRAY_D)
    line(c, 2, 2, 2, 29, WHITE)
    line(c, 29, 2, 29, 29, WHITE)
    line(c, 2, 2, 29, 2, WHITE)
    rect(c, 12, 10, 3, 12, WHITE)
    rect(c, 12, 10, 7, 3, WHITE)
    rect(c, 16, 10, 3, 7, WHITE)
    rect(c, 12, 15, 7, 3, WHITE)


def tile_market_stall(c):
    for i, x in enumerate(range(2, 30, 4)):
        rect(c, x, 2, 4, 7, RED if i % 2 == 0 else WHITE)
    line(c, 2, 9, 29, 9, RED_D)
    for i, x in enumerate(range(2, 30, 4)):
        disc(c, x + 2, 9, 2, RED if i % 2 == 0 else WHITE)
    rect(c, 3, 9, 2, 19, BROWN_D)
    rect(c, 27, 9, 2, 19, BROWN_D)
    rect(c, 4, 20, 24, 8, BUN)
    rect(c, 4, 20, 24, 3, BUN_D)


# --- market ground tiles (seamless: grout/soil sits on all four edges) -------
COBBLE_GROUT = "#4f4842"
COBBLE_STONE = "#9c8d79"
COBBLE_STONE_L = "#b9ab97"
COBBLE_STONE_D = "#6f6355"
COBBLE_STONE_ALT = "#8a7c69"
COBBLE_STONE_ALT_D = "#63584c"


def _cobble(c, stone, lit, shade):
    """A 4x4 grid of rounded stones separated by grout; the grout falls on the
    tile edges so instances abut without a visible seam."""
    rect(c, 0, 0, 32, 32, COBBLE_GROUT)
    for gy in range(0, 32, 8):
        for gx in range(0, 32, 8):
            rect(c, gx + 1, gy + 1, 6, 6, stone)
            px(c, gx + 1, gy + 1, lit)
            px(c, gx + 6, gy + 6, shade)
            px(c, gx + 4, gy + 3, shade)


def tile_market_cobble(c):
    _cobble(c, COBBLE_STONE, COBBLE_STONE_L, COBBLE_STONE_D)


def tile_market_cobble_alt(c):
    _cobble(c, COBBLE_STONE_ALT, COBBLE_STONE, COBBLE_STONE_ALT_D)


def tile_market_grass(c):
    rect(c, 0, 0, 32, 32, GREEN_D)
    for x, y in [(3, 8), (8, 14), (14, 6), (19, 12), (25, 9), (5, 22),
                 (12, 27), (18, 20), (24, 28), (29, 17), (10, 4), (28, 5)]:
        line(c, x, y, x, y - 3, GREEN)
        px(c, x + 1, y - 3, GREEN_L)


TILES = {
    "sidewalk": tile_sidewalk, "grass": tile_grass, "road": tile_road,
    "plaza": tile_plaza, "parking_spot": tile_parking,
    "market_stall": tile_market_stall, "market_cobble": tile_market_cobble,
    "market_cobble_alt": tile_market_cobble_alt, "market_grass": tile_market_grass,
}


# ===========================================================================
# UI ICONS (16x16)
# ===========================================================================
def ui_coin(c):
    disc_o(c, 8, 8, 7, GOLD, YELLOW_D)
    disc(c, 8, 8, 5, YELLOW)
    rect(c, 7, 4, 2, 9, YELLOW_D)
    line(c, 6, 6, 10, 6, YELLOW_D)
    line(c, 6, 8, 10, 8, YELLOW_D)
    line(c, 6, 10, 10, 10, YELLOW_D)
    px(c, 6, 5, WHITE)


def ui_dollar(c):
    rect(c, 1, 4, 14, 8, GREEN)
    rect(c, 1, 4, 14, 8, GREEN_D, fill=False)
    disc(c, 8, 8, 2, GREEN_L)
    px(c, 8, 5, WHITE)
    px(c, 8, 8, WHITE)
    px(c, 8, 11, WHITE)
    px(c, 3, 5, GREEN_L)
    px(c, 12, 10, GREEN_L)


def ui_clock(c):
    disc_o(c, 8, 8, 7, WHITE, OUTLINE)
    disc(c, 8, 8, 6, CREAM)
    line(c, 8, 8, 8, 4, OUTLINE)
    line(c, 8, 8, 11, 8, OUTLINE)
    px(c, 8, 8, RED)
    for x, y in [(8, 2), (8, 14), (2, 8), (14, 8)]:
        px(c, x, y, OUTLINE)


def ui_star(c):
    polyfill(c, star_points(8, 8, 7, 3), YELLOW)
    px(c, 6, 6, WHITE)


def ui_heart(c):
    disc(c, 5, 6, 3, RED)
    disc(c, 10, 6, 3, RED)
    polyfill(c, [(2, 7), (13, 7), (8, 14)], RED)
    px(c, 4, 5, RED_L)
    px(c, 5, 4, RED_L)


def ui_freshness(c):
    for y in range(2, 14):
        for x in range(2, 14):
            u = (x - 8) + (y - 8)
            v = (x - 8) - (y - 8)
            if (u / 8) ** 2 + (v / 4.2) ** 2 <= 1:
                px(c, x, y, GREEN)
    line(c, 3, 13, 13, 3, GREEN_D)
    px(c, 6, 6, GREEN_L)


def ui_order_ticket(c):
    rect(c, 3, 2, 10, 12, WHITE)
    rect(c, 3, 2, 10, 12, GRAY, fill=False)
    for y in (5, 7, 9, 11):
        line(c, 5, y, 11, y, GRAY)
    rect(c, 6, 1, 4, 2, RED)


def ui_inventory_slot(c):
    rect(c, 2, 2, 12, 12, GRAY_D)
    rect(c, 3, 3, 10, 10, NIGHT)
    rect(c, 2, 2, 12, 12, GRAY_L, fill=False)
    px(c, 4, 4, GRAY)
    px(c, 11, 11, GRAY)


def ui_arrow(c):
    polyfill(c, [(3, 5), (9, 5), (9, 3), (14, 8), (9, 13), (9, 11), (3, 11)], BLUE_L)
    rect(c, 3, 5, 6, 6, BLUE)


def ui_plus(c):
    rect(c, 6, 3, 4, 10, GREEN)
    rect(c, 3, 6, 10, 4, GREEN)
    rect(c, 6, 3, 4, 10, GREEN_D, fill=False)


def ui_minus(c):
    rect(c, 3, 6, 10, 4, RED)
    rect(c, 3, 6, 10, 4, RED_D, fill=False)


def ui_low_stock_warning(c):
    polyfill(c, [(8, 2), (14, 13), (2, 13)], YELLOW_D)
    polyfill(c, [(8, 4), (13, 13), (3, 13)], YELLOW)
    rect(c, 7, 6, 2, 3, OUTLINE)
    px(c, 7, 11, OUTLINE)
    px(c, 8, 11, OUTLINE)


def ui_truck_icon(c):
    rect(c, 1, 5, 8, 6, RED)
    rect(c, 9, 7, 4, 4, BLUE)
    px(c, 10, 8, BLUE_L)
    disc(c, 4, 12, 2, OUTLINE)
    disc(c, 11, 12, 2, OUTLINE)
    px(c, 4, 12, GRAY_L)
    px(c, 11, 12, GRAY_L)


def ui_checkmark(c):
    line(c, 3, 8, 6, 12, GREEN)
    line(c, 4, 8, 7, 12, GREEN)
    line(c, 6, 12, 13, 3, GREEN)
    line(c, 7, 12, 14, 3, GREEN)


UI = {
    "coin": ui_coin,
    "truck_icon": ui_truck_icon,
}


# ===========================================================================
# VEHICLES
# ===========================================================================
def veh_delivery_van(c):  # 48x32
    rect(c, 3, 9, 30, 15, RED)
    rect(c, 3, 9, 30, 15, RED_D, fill=False)
    polyfill(c, [(33, 9), (44, 15), (44, 24), (33, 24)], WHITE)
    line(c, 33, 9, 44, 15, OUTLINE)
    line(c, 44, 15, 44, 24, OUTLINE)
    line(c, 33, 24, 44, 24, OUTLINE)
    line(c, 33, 9, 33, 24, OUTLINE)
    polyfill(c, [(34, 11), (41, 15), (41, 18), (34, 18)], BLUE_L)
    rect(c, 8, 13, 18, 7, WHITE)
    disc(c, 12, 16, 2, GREEN)
    disc(c, 16, 16, 2, RED_L)
    disc(c, 20, 16, 2, ORANGE)
    rect(c, 44, 20, 2, 4, GRAY_D)
    disc(c, 12, 24, 4, OUTLINE)
    disc(c, 12, 24, 2, STEEL)
    disc(c, 37, 24, 4, OUTLINE)
    disc(c, 37, 24, 2, STEEL)


def veh_cargo_truck(c):  # 64x32
    rect(c, 2, 6, 40, 18, CREAM_D)
    rect(c, 2, 6, 40, 18, BROWN_D, fill=False)
    for x in range(8, 42, 6):
        line(c, x, 7, x, 22, CREAM)
    rect(c, 42, 12, 16, 12, BLUE)
    rect(c, 42, 12, 16, 12, BLUE_D, fill=False)
    rect(c, 50, 14, 6, 5, BLUE_L)
    rect(c, 56, 18, 4, 6, BLUE_D)
    rect(c, 58, 22, 3, 3, GRAY_D)
    for wx in (12, 24, 50):
        disc(c, wx, 24, 4, OUTLINE)
        disc(c, wx, 24, 2, STEEL)


VEHICLES = {"delivery_van": veh_delivery_van}


# ===========================================================================
# CHARACTERS (48x48) — one `person` builder, varied by color + accessory
# ===========================================================================
def person(c, shirt, pants, hair, skin=SKIN, hat=None):
    ol = OUTLINE
    # legs + shoes
    rect(c, 18, 39, 5, 8, pants)
    rect(c, 25, 39, 5, 8, pants)
    frect(c, 18 * S, 39 * S, 2, 8 * S, shade(pants, 1.15))  # lit left leg edge
    fline(c, 24 * S, 39 * S, 24 * S, 46 * S, shade(pants, 0.72))  # leg-gap shadow
    rect(c, 17, 46, 7, 2, ol)
    rect(c, 24, 46, 7, 2, ol)
    fpx(c, 18 * S, 46 * S, STEEL_D)                        # shoe shine
    fpx(c, 25 * S, 46 * S, STEEL_D)
    # torso with shading + placket + collar
    rect(c, 14, 23, 20, 17, shirt)
    frect(c, 15 * S, 23 * S, 3 * S, 17 * S, shade(shirt, 1.15))  # lit left side
    frect(c, 30 * S, 23 * S, 4 * S, 17 * S, shade(shirt, 0.78))  # shaded right
    fline(c, 24 * S, 24 * S, 24 * S, 31 * S, shade(shirt, 0.82))  # placket
    rect(c, 14, 23, 20, 17, ol, fill=False)
    fline(c, 21 * S, 23 * S, 24 * S, 26 * S, ol)           # collar V
    fline(c, 27 * S, 23 * S, 24 * S, 26 * S, ol)
    # arms
    rect(c, 11, 24, 4, 13, shirt)
    rect(c, 11, 24, 4, 13, ol, fill=False)
    rect(c, 33, 24, 4, 13, shirt)
    frect(c, 34 * S, 24 * S, 3 * S, 13 * S, shade(shirt, 0.78))
    rect(c, 33, 24, 4, 13, ol, fill=False)
    fline(c, 11 * S, 34 * S, 14 * S + 1, 34 * S, shade(shirt, 0.8))  # cuffs
    fline(c, 33 * S, 34 * S, 36 * S + 1, 34 * S, shade(shirt, 0.8))
    disc(c, 13, 38, 2, skin)
    disc(c, 35, 38, 2, skin)
    fpx(c, 12 * S, 37 * S, SKIN_L)
    # neck
    rect(c, 22, 20, 4, 4, skin)
    frect(c, 22 * S, 22 * S, 4 * S, 2 * S, shade(skin, 0.8))  # under-chin shadow
    # head
    disc(c, 24, 13, 8, ol)
    disc(c, 24, 13, 7, skin)
    fdisc(c, 20 * S, 10 * S, 4, SKIN_L)                    # forehead highlight
    fdisc(c, 30 * S, 16 * S, 3, SKIN_D)                    # jaw shadow
    fpx(c, 16 * S + 1, 13 * S, skin)                       # ears
    fpx(c, 31 * S, 13 * S, skin)
    fpx(c, 31 * S, 13 * S + 1, SKIN_D)
    # hair / hat
    if hat == "chef":
        disc(c, 20, 5, 4, WHITE)
        disc(c, 24, 3, 5, WHITE)
        disc(c, 28, 5, 4, WHITE)
        rect(c, 18, 7, 12, 4, WHITE)
        rect(c, 18, 7, 12, 4, GRAY_L, fill=False)
    elif hat == "cap":
        half_disc(c, 24, 12, 8, ol, down=False)
        half_disc(c, 24, 12, 7, hair, down=False)
        rect(c, 24, 10, 11, 2, hair)
        rect(c, 24, 10, 11, 2, ol, fill=False)
    elif hat == "beanie":
        half_disc(c, 24, 13, 8, ol, down=False)
        half_disc(c, 24, 12, 7, hair, down=False)
        rect(c, 16, 10, 16, 2, ol)
    else:
        half_disc(c, 24, 13, 8, ol, down=False)
        half_disc(c, 24, 13, 6, hair, down=False)
    # face: eyes with catchlight, brows, nose, cheeks, smile
    for ex in (21, 27):
        fdisc(c, ex * S + 1, 14 * S, 2, WHITE)
        fdisc(c, ex * S + 1, 14 * S, 1, ol)
        fpx(c, ex * S, 13 * S, WHITE)                   # catchlight
    fline(c, 19 * S + 1, 12 * S + 1, 22 * S + 1, 12 * S + 1, ol)  # brows
    fline(c, 26 * S, 12 * S + 1, 28 * S + 1, 12 * S + 1, ol)
    fpx(c, 24 * S, 16 * S, SKIN_D)                       # nose
    fpx(c, 24 * S, 16 * S + 1, SKIN_D)
    fpx(c, 19 * S, 17 * S, PINK)                         # cheeks
    fpx(c, 30 * S, 17 * S, PINK)
    line(c, 22, 18, 26, 18, SKIN_D)                      # smile
    fpx(c, 21 * S + 1, 17 * S + 1, SKIN_D)
    fpx(c, 27 * S, 17 * S + 1, SKIN_D)


def char_chef(c):
    person(c, WHITE, NIGHT, BROWN, hat="chef")
    rect(c, 16, 27, 16, 12, CREAM)
    rect(c, 16, 27, 16, 12, GRAY, fill=False)
    line(c, 20, 22, 28, 22, RED)


def make_customer(shirt, pants, hair, hat=None, tie=False, glasses=False,
                  camera=False, vest=None, skin=SKIN):
    def draw(c):
        person(c, shirt, pants, hair, skin=skin, hat=hat)
        if vest:
            rect(c, 15, 24, 18, 12, vest)
            rect(c, 15, 24, 18, 12, OUTLINE, fill=False)
            rect(c, 22, 24, 4, 12, shirt)
        if tie:
            line(c, 24, 24, 24, 33, RED)
            px(c, 24, 23, RED_D)
            px(c, 23, 25, RED)
            px(c, 25, 25, RED)
        if glasses:
            rect(c, 19, 13, 4, 3, OUTLINE, fill=False)
            rect(c, 25, 13, 4, 3, OUTLINE, fill=False)
            px(c, 23, 14, OUTLINE)
        if camera:
            rect(c, 21, 28, 6, 4, OUTLINE)
            px(c, 24, 30, BLUE_L)
            line(c, 20, 27, 28, 25, DARK)
    return draw


CHARACTERS = {
    "chef_player": char_chef,
    "customer_business": make_customer(NIGHT, GRAY_D, DARK, tie=True),
    "customer_student": make_customer(BLUE, DARK, BROWN, hat="cap"),
    "customer_tourist": make_customer(YELLOW, BLUE, BROWN, hat="cap", camera=True),
    "customer_family": make_customer(PINK, BROWN_D, BROWN_L),
    "customer_foodie": make_customer(TEAL, DARK, PURPLE, glasses=True),
    "customer_senior": make_customer(GREEN, GRAY_D, GRAY_L, skin=SKIN_L),
    "customer_kid": make_customer(RED, BLUE_D, BROWN),
    "customer_construction": make_customer(BROWN_L, BROWN_D, BROWN, hat="cap", vest=GOLD),
    "customer_cyclist": make_customer(BLUE_L, NIGHT, DARK, hat="beanie"),
}


# ===========================================================================
# BUILDINGS (64x64) — suppliers + warehouse
# ===========================================================================
def _sign(c, emblem):
    rect(c, 18, 11, 28, 9, WHITE)
    rect(c, 18, 11, 28, 9, OUTLINE, fill=False)
    emblem(c)


def building_base(c, wall, roof, door=BROWN_D):
    ol = OUTLINE
    # wall with sunlit top, shadowed base, faint course lines
    rect(c, 6, 22, 52, 38, wall)
    frect(c, 6 * S, 22 * S, 52 * S, 4 * S, shade(wall, 1.12))
    frect(c, 6 * S, 54 * S, 52 * S, 6 * S, shade(wall, 0.8))
    for by in range(27, 60, 5):
        fline(c, 7 * S, by * S, 56 * S, by * S, shade(wall, 0.92))
    fline(c, 6 * S, 23 * S, 57 * S, 23 * S, shade(roof, 0.55))  # eave shadow
    rect(c, 6, 22, 52, 38, ol, fill=False)
    # roof: base + shaded lower shingle course + ridge highlight
    polyfill(c, [(3, 22), (61, 22), (53, 9), (11, 9)], roof)
    polyfill(c, [(4, 22), (60, 22), (57, 18), (7, 18)], shade(roof, 0.78))
    fline(c, 12 * S, 10 * S, 52 * S, 10 * S, shade(roof, 1.2))
    line(c, 3, 22, 61, 22, ol)
    # door: lit jamb, recessed panels, threshold, knob
    rect(c, 27, 45, 11, 15, door)
    frect(c, 27 * S, 45 * S, 2, 15 * S, shade(door, 1.25))
    frect(c, 29 * S, 47 * S, 7 * S, 5 * S, shade(door, 0.7), fill=False)
    frect(c, 29 * S, 53 * S, 7 * S, 5 * S, shade(door, 0.7), fill=False)
    rect(c, 27, 45, 11, 15, ol, fill=False)
    rect(c, 26, 59, 13, 1, GRAY_D)
    disc(c, 35, 53, 1, GOLD)
    fpx(c, 35 * S, 52 * S, WHITE)
    # windows: glass glint, mullions, sill, flower box
    for wx in (11, 45):
        rect(c, wx, 28, 8, 8, BLUE_L)
        fline(c, (wx + 1) * S, 29 * S, (wx + 5) * S, 30 * S, shade(BLUE_L, 1.3))
        rect(c, wx, 28, 8, 8, ol, fill=False)
        line(c, wx + 4, 28, wx + 4, 35, ol)
        line(c, wx, 32, wx + 7, 32, ol)
        rect(c, wx - 1, 36, 10, 1, shade(wall, 0.65))
        rect(c, wx, 37, 8, 2, GREEN_D)
        for fx in (wx + 1, wx + 4, wx + 6):
            fpx(c, fx * S + 1, 37 * S, RED)


def bld_produce_farm(c):
    building_base(c, CREAM, RED_D)
    rect(c, 49, 30, 9, 22, STEEL)
    rect(c, 49, 30, 9, 22, STEEL_D, fill=False)
    half_disc(c, 53, 30, 5, STEEL_D, down=False)
    _sign(c, lambda cc: (tri(cc, 30, 19, 34, 19, 32, 12, ORANGE),
                         px(cc, 32, 12, GREEN), px(cc, 30, 13, GREEN)))


def bld_butcher(c):
    building_base(c, WHITE, RED_D)
    _sign(c, lambda cc: (ellipse(cc, 32, 15, 6, 3, PATTY),
                         ellipse(cc, 32, 15, 5, 2, PINK)))


def bld_bakery(c):
    building_base(c, "#f4d9a8", BROWN)
    for i, x in enumerate(range(8, 56, 6)):
        rect(c, x, 37, 6, 4, RED if i % 2 == 0 else WHITE)
    _sign(c, lambda cc: (half_disc(cc, 32, 18, 6, BUN, down=False),
                         rect(cc, 26, 18, 12, 1, BUN_D)))


def bld_dairy(c):
    building_base(c, WHITE, BLUE)
    _sign(c, lambda cc: (rect(cc, 29, 12, 6, 7, BLUE_L),
                         line(cc, 29, 12, 32, 10, GRAY_L),
                         line(cc, 35, 12, 32, 10, GRAY_L)))


def bld_wholesale_market(c):
    building_base(c, CREAM_D, GREEN_D)
    for i, x in enumerate(range(8, 56, 6)):
        rect(c, x, 37, 6, 4, GREEN if i % 2 == 0 else WHITE)
    _sign(c, lambda cc: (disc(cc, 27, 15, 2, RED), disc(cc, 32, 15, 2, GREEN),
                         disc(cc, 37, 15, 2, ORANGE)))


def bld_coffee_roaster(c):
    building_base(c, "#c8a074", COFFEE)
    rect(c, 44, 4, 6, 8, GRAY_D)  # chimney
    for dy in (2, 0):
        disc(c, 47, 4 + dy, 2, GRAY_L)
    _sign(c, lambda cc: (ellipse(cc, 32, 15, 3, 4, COFFEE),
                         line(cc, 32, 12, 32, 18, COFFEE_L)))


def bld_drink_distributor(c):
    building_base(c, "#a8c8e0", BLUE_D)
    _sign(c, lambda cc: (rect(cc, 30, 13, 4, 6, BLUE),
                         rect(cc, 31, 11, 2, 2, BLUE_D),
                         rect(cc, 30, 15, 4, 2, WHITE)))


def bld_warehouse(c):
    ol = OUTLINE
    rect(c, 5, 18, 54, 42, STEEL)
    rect(c, 5, 18, 54, 42, ol, fill=False)
    rect(c, 5, 13, 54, 6, STEEL_D)
    rect(c, 5, 13, 54, 6, ol, fill=False)
    for x in range(9, 58, 4):
        line(c, x, 20, x, 59, STEEL_D)
    rect(c, 22, 34, 20, 26, GRAY_D)
    rect(c, 22, 34, 20, 26, ol, fill=False)
    for y in range(37, 60, 3):
        line(c, 23, y, 41, y, GRAY)
    rect(c, 18, 20, 28, 9, BLUE)
    rect(c, 18, 20, 28, 9, ol, fill=False)
    rect(c, 29, 23, 6, 4, BUN)


BUILDINGS = {
    "produce_farm": bld_produce_farm, "butcher": bld_butcher, "bakery": bld_bakery,
    "dairy": bld_dairy, "wholesale_market": bld_wholesale_market,
    "coffee_roaster": bld_coffee_roaster, "drink_distributor": bld_drink_distributor,
    "warehouse": bld_warehouse,
}


# ===========================================================================
# TRUCKS (96x64) — the hero assets: 5 cuisines x 2 tiers
# ===========================================================================
def truck_base(c, body, trim, tier=1):
    ol = OUTLINE
    ellipse(c, 48, 60, 40, 3, "#0000004d")
    # box body with volume — opaque tints of the body color (canvas can't blend)
    rect(c, 8, 20, 72, 30, body)
    frect(c, 18, 41, 142, 6, shade(body, 1.16))   # top highlight band
    frect(c, 18, 88, 142, 10, shade(body, 0.7))   # bottom shadow band
    for sx in (32, 56):                            # panel seams
        fline(c, sx * S, 43, sx * S, 97, shade(body, 0.78))
    for rx in range(20, 78, 6):                    # rivets
        fpx(c, rx * S, 35, shade(body, 1.3))
    # wheel arches (behind the wheels)
    for wx in (26, 68):
        half_disc(c, wx, 50, 10, ol, down=False)
        half_disc(c, wx, 50, 9, body, down=False)
    rect(c, 8, 20, 72, 30, ol, fill=False)
    # cab (right)
    polyfill(c, [(80, 24), (91, 32), (91, 50), (80, 50)], body)
    line(c, 80, 24, 91, 32, ol)
    line(c, 91, 32, 91, 50, ol)
    line(c, 80, 50, 91, 50, ol)
    polyfill(c, [(82, 27), (89, 33), (89, 39), (82, 39)], BLUE_L)
    fline(c, 83 * S, 28 * S, 88 * S, 30 * S, WHITE)  # windshield glint
    rect(c, 79, 30, 2, 3, ol)                        # side mirror
    fpx(c, 78 * S, 31 * S, STEEL)
    disc(c, 89, 45, 3, YELLOW_D)                     # headlight
    disc(c, 89, 45, 2, YELLOW)
    fpx(c, 89 * S, 45 * S, WHITE)
    rect(c, 80, 48, 12, 2, GRAY_D)                    # bumper
    # roof trim
    rect(c, 8, 16, 74, 4, trim)
    rect(c, 8, 16, 74, 4, ol, fill=False)
    # serving window
    rect(c, 14, 26, 40, 16, NIGHT)
    fline(c, 16 * S, 30 * S, 30 * S, 27 * S, shade(NIGHT, 1.9))  # glass glints
    fline(c, 22 * S, 40 * S, 42 * S, 33 * S, shade(NIGHT, 1.4))
    rect(c, 14, 26, 40, 16, ol, fill=False)
    rect(c, 12, 42, 44, 3, trim)
    rect(c, 12, 42, 44, 3, ol, fill=False)
    for bx in (16, 50):                              # ledge support brackets
        rect(c, bx, 45, 2, 3, GRAY_D)
    # awning with scallop shading
    for i, x in enumerate(range(12, 56, 6)):
        col = trim if i % 2 == 0 else WHITE
        rect(c, x, 20, 6, 6, col)
        disc(c, x + 3, 26, 2, col)
        px(c, x, 20, shade(col, 1.18))               # scallop top highlight
        fline(c, x * S, 25 * S + 1, (x + 6) * S - 1, 25 * S + 1, shade(col, 0.72))
    # menu board inside — little colored menu items
    rect(c, 44, 29, 8, 11, WHITE)
    rect(c, 44, 29, 8, 11, GRAY_D, fill=False)
    for yy, mc in ((32, RED), (35, GREEN), (38, BLUE)):
        fpx(c, 45 * S, yy * S, mc)
        fline(c, 46 * S, yy * S, 50 * S, yy * S, GRAY)
    # wheels with hubcap bolts + spark
    for wx in (26, 68):
        disc(c, wx, 50, 7, ol)
        disc(c, wx, 50, 4, GRAY_D)
        disc(c, wx, 50, 2, STEEL)
        for bx, by in ((-2, 0), (2, 0), (0, -2), (0, 2)):
            fpx(c, wx * S + bx, 50 * S + by, GRAY_L)
        fpx(c, wx * S - 1, 50 * S - 1, WHITE)
    # tier upgrades
    if tier >= 2:
        for x in range(12, 56, 4):
            px(c, x, 15, YELLOW)
        rect(c, 8, 47, 72, 2, GOLD)
        disc(c, 89, 41, 1, WHITE)


def emb_burger(c, cx=64, cy=32):
    ellipse(c, cx, cy - 3, 7, 3, BUN)
    rect(c, cx - 6, cy, 13, 2, GREEN)
    rect(c, cx - 6, cy + 2, 13, 2, PATTY)
    ellipse(c, cx, cy + 5, 7, 2, BUN_D)


def emb_taco(c, cx=64, cy=32):
    half_disc(c, cx, cy, 7, YELLOW, down=True)
    rect(c, cx - 6, cy - 2, 13, 2, GREEN)
    for x in range(cx - 5, cx + 6, 3):
        px(c, x, cy - 3, RED)


def emb_cup(c, cx=64, cy=31):
    polyfill(c, [(cx - 5, cy - 4), (cx + 5, cy - 4), (cx + 4, cy + 6), (cx - 4, cy + 6)], WHITE)
    ellipse(c, cx, cy - 4, 5, 1, COFFEE)
    line(c, cx - 2, cy - 8, cx - 2, cy - 5, GRAY_L)
    line(c, cx + 2, cy - 9, cx + 2, cy - 5, GRAY_L)


def emb_bowl(c, cx=64, cy=31):
    half_disc(c, cx, cy, 7, RED_D, down=True)
    ellipse(c, cx, cy, 6, 2, GOLD)
    for x in range(cx - 4, cx + 5, 2):
        px(c, x, cy - 1, YELLOW)
    px(c, cx + 4, cy - 3, GREEN)


def emb_icecream(c, cx=64, cy=33):
    tri(c, cx - 4, cy - 2, cx + 4, cy - 2, cx, cy + 6, BUN)
    disc(c, cx, cy - 4, 4, PINK)
    disc(c, cx - 2, cy - 6, 2, WHITE)
    px(c, cx, cy - 9, RED)


def make_truck(body, trim, emblem, tier):
    def draw(c):
        truck_base(c, body, trim, tier)
        emblem(c)
    return draw


_TRUCK_DEFS = [
    ("burger", RED, YELLOW, emb_burger),
    ("taco", ORANGE, GREEN, emb_taco),
    ("coffee", COFFEE_L, CREAM, emb_cup),
    ("noodle", RED_D, GOLD, emb_bowl),
    ("dessert", PINK, WHITE, emb_icecream),
]
TRUCKS = {}
for _name, _body, _trim, _emb in _TRUCK_DEFS:
    TRUCKS[f"truck_{_name}"] = make_truck(_body, _trim, _emb, 1)
    TRUCKS[f"truck_{_name}_tier2"] = make_truck(_body, _trim, _emb, 2)


# ===========================================================================
# Registry + build loop
# ===========================================================================
CATEGORIES = {
    "ingredients": ((32, 32), INGREDIENTS),
    "food": ((32, 32), FOOD),
    "supply": ((32, 32), SUPPLY),
    "equipment": ((32, 32), EQUIPMENT),
    "tiles": ((32, 32), TILES),
    "ui": ((16, 16), UI),
    "vehicles": (None, VEHICLES),
    "characters": ((48, 48), CHARACTERS),
    "buildings": ((64, 64), BUILDINGS),
    "trucks": ((96, 64), TRUCKS),
}

_SIZES = {"delivery_van": (48, 32)}


def build_all(only=None):
    counts = {}
    for cat, (size, reg) in CATEGORIES.items():
        if only and cat not in only:
            continue
        for name, fn in reg.items():
            c = new_canvas(*(size or _SIZES[name]))
            fn(c)
            save(c, cat, name)
        counts[cat] = len(reg)
    return counts


if __name__ == "__main__":
    only = sys.argv[1:] or None
    counts = build_all(only)
    total = sum(counts.values())
    for cat, n in counts.items():
        print(f"  {cat:12} {n}")
    print(f"total: {total} sprites")
