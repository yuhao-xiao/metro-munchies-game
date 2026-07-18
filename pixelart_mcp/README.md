# pixelart_mcp

An MCP server that lets an AI agent create pixel art by editing an
indexed-color grid one operation at a time — `set_pixel`, `draw_rect`,
`draw_line`, `flood_fill`, `mirror` — the way a human would in a pixel
editor. It is deliberately **not** a wrapper around a text-to-image model:
there is no image generation anywhere in this server, only deterministic
rendering of the operations the agent chose.

Each canvas can be inspected two ways:

- `get_canvas_grid` returns the exact palette and per-pixel indices, so an
  agent can reason precisely about positions and colors without vision.
- `get_canvas_preview` renders an upscaled PNG (nearest-neighbor, so small
  sprites stay crisp) for visual inspection by a multimodal client.

## Install

```bash
python3 -m venv .venv && source .venv/bin/activate  # if not already set up
pip install -r pixelart_mcp/requirements.txt
```

## Run

```bash
python -m pixelart_mcp
```

This starts an MCP server over stdio. Register it with an MCP-capable
client, e.g. for Claude Code:

```bash
claude mcp add pixelart -- python -m pixelart_mcp
```

## Tools

| Tool                 | Purpose                                              |
|----------------------|-------------------------------------------------------|
| `create_canvas`      | New named canvas of a given width/height/background   |
| `list_canvases`      | List canvas names currently in memory                 |
| `delete_canvas`      | Drop a canvas                                          |
| `set_palette`        | Pre-register colors in a fixed index order             |
| `set_pixel`          | Set one pixel                                          |
| `draw_rect`          | Filled or outlined rectangle                           |
| `draw_line`          | Straight line between two points                       |
| `flood_fill`         | Fill a contiguous region                                |
| `mirror`             | Reflect one half of the canvas for symmetric sprites    |
| `clear_canvas`       | Reset to background (or a given color)                  |
| `get_canvas_grid`    | Exact palette + pixel-index data                        |
| `get_canvas_preview` | Upscaled PNG for visual inspection                      |
| `export_png`         | Save a PNG under `pixelart_mcp/output/`                 |

Colors are hex strings: `#RGB`, `#RRGGBB`, or `#RRGGBBAA`.

## Tests

```bash
pytest pixelart_mcp/
```

Core canvas tests (`test_canvas.py`) don't require `mcp` to be installed,
only Pillow for the image-export tests; `test_server.py` skips itself if
the `mcp` package isn't installed.
