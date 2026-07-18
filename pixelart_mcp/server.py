"""MCP server exposing a pixel-art editor to AI agents.

Deliberately not text-to-image: an agent builds a sprite the way a human
would in a pixel editor, one discrete operation (set_pixel, rect, line,
flood_fill, mirror) at a time against an indexed-color grid. Two ways to
inspect progress are provided: `get_canvas_grid` returns the exact
palette + pixel indices for precise reasoning, and `get_canvas_preview`
renders an upscaled PNG for visual inspection.
"""

from __future__ import annotations

import re
from pathlib import Path

from mcp.server.fastmcp import FastMCP, Image

from .canvas import PixelCanvas

mcp = FastMCP("pixelart")

_canvases: dict[str, PixelCanvas] = {}
_OUTPUT_DIR = Path(__file__).parent / "output"
_FILENAME_RE = re.compile(r"^[A-Za-z0-9_\-]+\.png$")


def _get_canvas(name: str) -> PixelCanvas:
    try:
        return _canvases[name]
    except KeyError:
        raise ValueError(f"No canvas named {name!r}. Call create_canvas first.") from None


@mcp.tool()
def create_canvas(name: str, width: int, height: int, background: str = "#00000000") -> str:
    """Create a new pixel-art canvas of the given size, addressed by name."""
    if name in _canvases:
        raise ValueError(f"Canvas {name!r} already exists.")
    _canvases[name] = PixelCanvas(width, height, background)
    return f"Created {width}x{height} canvas {name!r}."


@mcp.tool()
def list_canvases() -> list[str]:
    """List the names of all canvases currently in memory."""
    return sorted(_canvases)


@mcp.tool()
def delete_canvas(name: str) -> str:
    """Delete a canvas."""
    _get_canvas(name)
    del _canvases[name]
    return f"Deleted canvas {name!r}."


@mcp.tool()
def set_palette(name: str, colors: list[str]) -> dict[int, str]:
    """Pre-register hex colors on the canvas's palette in a fixed index order,
    so later ops and get_canvas_grid stay consistent and easy to reason about."""
    canvas = _get_canvas(name)
    canvas.palette.set_palette(colors)
    return canvas.palette.as_dict()


@mcp.tool()
def set_pixel(name: str, x: int, y: int, color: str) -> str:
    """Set a single pixel to a hex color (#RGB, #RRGGBB, or #RRGGBBAA)."""
    _get_canvas(name).set_pixel(x, y, color)
    return f"Set ({x},{y}) to {color} on {name!r}."


@mcp.tool()
def draw_rect(
    name: str, x: int, y: int, width: int, height: int, color: str, fill: bool = True
) -> str:
    """Draw a filled or outlined rectangle with top-left corner (x, y)."""
    _get_canvas(name).fill_rect(x, y, width, height, color, fill=fill)
    kind = "filled" if fill else "outlined"
    return f"Drew {kind} {width}x{height} rect at ({x},{y}) on {name!r}."


@mcp.tool()
def draw_line(name: str, x0: int, y0: int, x1: int, y1: int, color: str) -> str:
    """Draw a straight line between two points."""
    _get_canvas(name).draw_line(x0, y0, x1, y1, color)
    return f"Drew line ({x0},{y0})->({x1},{y1}) on {name!r}."


@mcp.tool()
def flood_fill(name: str, x: int, y: int, color: str) -> str:
    """Flood-fill the contiguous region containing (x, y) with a color."""
    _get_canvas(name).flood_fill(x, y, color)
    return f"Flood-filled the region at ({x},{y}) on {name!r}."


@mcp.tool()
def mirror(name: str, axis: str = "vertical") -> str:
    """Mirror one half of the canvas onto the other for symmetric sprites.
    axis is 'vertical' (left half copied onto right) or 'horizontal' (top onto bottom)."""
    _get_canvas(name).mirror(axis)
    return f"Mirrored {name!r} across the {axis} axis."


@mcp.tool()
def clear_canvas(name: str, color: str | None = None) -> str:
    """Reset every pixel to a color, defaulting to the canvas's original background."""
    _get_canvas(name).clear(color)
    return f"Cleared {name!r}."


@mcp.tool()
def get_canvas_grid(name: str) -> dict:
    """Return the exact pixel data as {width, height, palette, rows}, where rows
    are palette indices. Use this for precise, non-visual reasoning about pixels."""
    return _get_canvas(name).to_grid_dict()


@mcp.tool()
def get_canvas_preview(name: str, scale: int = 8) -> Image:
    """Render the canvas to a PNG, upscaled with nearest-neighbor so small sprites
    are visible, and return it for visual inspection."""
    if not (1 <= scale <= 32):
        raise ValueError("scale must be between 1 and 32.")
    canvas = _get_canvas(name)
    return Image(data=canvas.png_bytes(scale=scale), format="png")


@mcp.tool()
def export_png(name: str, filename: str, scale: int = 1) -> str:
    """Save the canvas as a PNG under this server's output/ directory. filename
    must be a bare name like 'hero.png' with no path separators."""
    if not _FILENAME_RE.match(filename):
        raise ValueError("filename must match [A-Za-z0-9_-]+.png with no path separators.")
    canvas = _get_canvas(name)
    _OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = _OUTPUT_DIR / filename
    canvas.export_png(path, scale=scale)
    return str(path)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
