import pytest

pytest.importorskip("mcp")

import asyncio

from pixelart_mcp import server


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _clear_canvases():
    server._canvases.clear()
    yield
    server._canvases.clear()


def test_all_expected_tools_are_registered():
    tool_names = {t.name for t in _run(server.mcp.list_tools())}
    assert tool_names == {
        "create_canvas",
        "list_canvases",
        "delete_canvas",
        "set_palette",
        "set_pixel",
        "draw_rect",
        "draw_line",
        "flood_fill",
        "mirror",
        "clear_canvas",
        "get_canvas_grid",
        "get_canvas_preview",
        "export_png",
    }


def test_create_and_edit_canvas_end_to_end():
    assert "sprite" in server.create_canvas("sprite", 4, 4)
    assert server.list_canvases() == ["sprite"]

    server.set_pixel("sprite", 0, 0, "#FF0000")
    data = server.get_canvas_grid("sprite")
    assert data["palette"][data["rows"][0][0]] == "#FF0000FF"

    server.delete_canvas("sprite")
    assert server.list_canvases() == []


def test_operating_on_unknown_canvas_raises():
    with pytest.raises(ValueError):
        server.set_pixel("nope", 0, 0, "#FFFFFF")


def test_export_png_rejects_path_traversal(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_OUTPUT_DIR", tmp_path)
    server.create_canvas("sprite", 2, 2)
    with pytest.raises(ValueError):
        server.export_png("sprite", "../evil.png")
    with pytest.raises(ValueError):
        server.export_png("sprite", "/etc/evil.png")
