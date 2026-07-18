"""Core pixel-art data model: an indexed-color grid with discrete drawing
primitives (set_pixel, rect, line, flood_fill, mirror). No image-generation
model involved anywhere here — a canvas is just a palette plus a grid of
palette indices, mutated one operation at a time, the same way a human would
use a pixel-art editor.
"""

from __future__ import annotations

import re
from pathlib import Path

RGBA = tuple[int, int, int, int]

_HEX_RE = re.compile(r"^#?([0-9A-Fa-f]{3}|[0-9A-Fa-f]{4}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})$")

MAX_DIMENSION = 512


def parse_color(color: str) -> RGBA:
    """Parse '#RGB', '#RGBA', '#RRGGBB', or '#RRGGBBAA' into an (r, g, b, a) tuple."""
    match = _HEX_RE.match(color.strip())
    if not match:
        raise ValueError(
            f"Invalid color {color!r}; expected hex like #RGB, #RRGGBB, or #RRGGBBAA."
        )
    digits = match.group(1)
    if len(digits) in (3, 4):
        digits = "".join(c * 2 for c in digits)
    if len(digits) == 6:
        digits += "FF"
    return (
        int(digits[0:2], 16),
        int(digits[2:4], 16),
        int(digits[4:6], 16),
        int(digits[6:8], 16),
    )


def _to_hex(rgba: RGBA) -> str:
    r, g, b, a = rgba
    return f"#{r:02X}{g:02X}{b:02X}{a:02X}"


def _bresenham_points(x0: int, y0: int, x1: int, y1: int) -> list[tuple[int, int]]:
    points = []
    dx = abs(x1 - x0)
    dy = -abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx + dy
    x, y = x0, y0
    while True:
        points.append((x, y))
        if x == x1 and y == y1:
            break
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x += sx
        if e2 <= dx:
            err += dx
            y += sy
    return points


class Palette:
    """Ordered, deduplicated set of colors. Indices are stable once assigned."""

    def __init__(self) -> None:
        self._colors: list[RGBA] = []
        self._index: dict[RGBA, int] = {}

    def get_or_add(self, color: str) -> int:
        rgba = parse_color(color)
        idx = self._index.get(rgba)
        if idx is not None:
            return idx
        idx = len(self._colors)
        self._colors.append(rgba)
        self._index[rgba] = idx
        return idx

    def set_palette(self, colors: list[str]) -> None:
        """Pre-register colors in a given order, fixing their index assignment."""
        for color in colors:
            self.get_or_add(color)

    def to_hex(self, index: int) -> str:
        return _to_hex(self._colors[index])

    def rgba(self, index: int) -> RGBA:
        return self._colors[index]

    def as_dict(self) -> dict[int, str]:
        return {i: _to_hex(c) for i, c in enumerate(self._colors)}


class PixelCanvas:
    def __init__(self, width: int, height: int, background: str = "#00000000") -> None:
        if not (1 <= width <= MAX_DIMENSION and 1 <= height <= MAX_DIMENSION):
            raise ValueError(f"width/height must be between 1 and {MAX_DIMENSION}.")
        self.width = width
        self.height = height
        self.palette = Palette()
        self._background_index = self.palette.get_or_add(background)
        self.grid: list[list[int]] = [
            [self._background_index] * width for _ in range(height)
        ]

    def _check_bounds(self, x: int, y: int) -> None:
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise ValueError(f"({x}, {y}) is outside the {self.width}x{self.height} canvas.")

    def set_pixel(self, x: int, y: int, color: str) -> None:
        self._check_bounds(x, y)
        self.grid[y][x] = self.palette.get_or_add(color)

    def get_pixel(self, x: int, y: int) -> str:
        self._check_bounds(x, y)
        return self.palette.to_hex(self.grid[y][x])

    def fill_rect(self, x: int, y: int, width: int, height: int, color: str, fill: bool = True) -> None:
        idx = self.palette.get_or_add(color)
        x0, y0 = max(x, 0), max(y, 0)
        x1, y1 = min(x + width, self.width), min(y + height, self.height)
        for yy in range(y0, y1):
            on_h_edge = yy == y or yy == y + height - 1
            for xx in range(x0, x1):
                on_v_edge = xx == x or xx == x + width - 1
                if fill or on_h_edge or on_v_edge:
                    self.grid[yy][xx] = idx

    def draw_line(self, x0: int, y0: int, x1: int, y1: int, color: str) -> None:
        idx = self.palette.get_or_add(color)
        for x, y in _bresenham_points(x0, y0, x1, y1):
            if 0 <= x < self.width and 0 <= y < self.height:
                self.grid[y][x] = idx

    def flood_fill(self, x: int, y: int, color: str) -> None:
        self._check_bounds(x, y)
        target = self.grid[y][x]
        new_idx = self.palette.get_or_add(color)
        if target == new_idx:
            return
        stack = [(x, y)]
        while stack:
            cx, cy = stack.pop()
            if not (0 <= cx < self.width and 0 <= cy < self.height):
                continue
            if self.grid[cy][cx] != target:
                continue
            self.grid[cy][cx] = new_idx
            stack.extend([(cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)])

    def mirror(self, axis: str = "vertical") -> None:
        """Copy one half of the canvas onto the other — the standard trick for
        drawing symmetric sprites without hand-editing every pixel twice."""
        if axis == "vertical":
            for row in self.grid:
                for x in range(self.width // 2):
                    row[self.width - 1 - x] = row[x]
        elif axis == "horizontal":
            for y in range(self.height // 2):
                self.grid[self.height - 1 - y] = list(self.grid[y])
        else:
            raise ValueError("axis must be 'vertical' or 'horizontal'.")

    def clear(self, color: str | None = None) -> None:
        idx = self.palette.get_or_add(color) if color else self._background_index
        self.grid = [[idx] * self.width for _ in range(self.height)]

    def to_grid_dict(self) -> dict:
        """Exact, structured representation (palette + row-of-indices) for an
        agent to reason precisely about pixel positions without needing vision."""
        return {
            "width": self.width,
            "height": self.height,
            "palette": self.palette.as_dict(),
            "rows": [list(row) for row in self.grid],
        }

    def to_image(self):
        from PIL import Image as PILImage

        img = PILImage.new("RGBA", (self.width, self.height))
        pixels = img.load()
        for y in range(self.height):
            for x in range(self.width):
                pixels[x, y] = self.palette.rgba(self.grid[y][x])
        return img

    def render_scaled(self, scale: int = 1):
        from PIL import Image as PILImage

        img = self.to_image()
        if scale != 1:
            img = img.resize(
                (self.width * scale, self.height * scale), resample=PILImage.NEAREST
            )
        return img

    def png_bytes(self, scale: int = 1) -> bytes:
        import io

        buf = io.BytesIO()
        self.render_scaled(scale).save(buf, format="PNG")
        return buf.getvalue()

    def export_png(self, path: str | Path, scale: int = 1) -> None:
        self.render_scaled(scale).save(path)
