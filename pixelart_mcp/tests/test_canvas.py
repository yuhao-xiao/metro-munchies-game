import pytest

from pixelart_mcp.canvas import PixelCanvas, parse_color


def test_parse_color_supports_short_and_long_hex_forms():
    assert parse_color("#F00") == (255, 0, 0, 255)
    assert parse_color("#FF0000") == (255, 0, 0, 255)
    assert parse_color("#FF000080") == (255, 0, 0, 128)
    assert parse_color("00FF00") == (0, 255, 0, 255)


def test_parse_color_rejects_garbage():
    with pytest.raises(ValueError):
        parse_color("not-a-color")


def test_new_canvas_is_filled_with_background():
    canvas = PixelCanvas(4, 3, background="#000000FF")
    for y in range(3):
        for x in range(4):
            assert canvas.get_pixel(x, y) == "#000000FF"


def test_set_pixel_and_get_pixel_roundtrip():
    canvas = PixelCanvas(4, 4)
    canvas.set_pixel(1, 2, "#FF00FF")
    assert canvas.get_pixel(1, 2) == "#FF00FFFF"
    assert canvas.get_pixel(0, 0) == "#00000000"


def test_set_pixel_out_of_bounds_raises():
    canvas = PixelCanvas(4, 4)
    with pytest.raises(ValueError):
        canvas.set_pixel(10, 10, "#FFFFFF")


def test_fill_rect_filled_vs_outline():
    canvas = PixelCanvas(5, 5)
    canvas.fill_rect(1, 1, 3, 3, "#FF0000", fill=True)
    for y in range(1, 4):
        for x in range(1, 4):
            assert canvas.get_pixel(x, y) == "#FF0000FF"

    canvas2 = PixelCanvas(5, 5)
    canvas2.fill_rect(1, 1, 3, 3, "#00FF00", fill=False)
    assert canvas2.get_pixel(2, 2) == "#00000000"  # center untouched
    assert canvas2.get_pixel(1, 1) == "#00FF00FF"  # corner is on the outline


def test_draw_line_connects_endpoints():
    canvas = PixelCanvas(5, 5)
    canvas.draw_line(0, 0, 4, 4, "#0000FF")
    for i in range(5):
        assert canvas.get_pixel(i, i) == "#0000FFFF"


def test_flood_fill_bounded_region():
    canvas = PixelCanvas(5, 5)
    canvas.fill_rect(1, 1, 3, 3, "#FFFFFF", fill=False)  # white border box
    canvas.flood_fill(2, 2, "#FF0000")  # fill interior of the box
    assert canvas.get_pixel(2, 2) == "#FF0000FF"
    assert canvas.get_pixel(0, 0) == "#00000000"  # outside untouched


def test_mirror_vertical_reflects_left_half_to_right():
    canvas = PixelCanvas(4, 2)
    canvas.set_pixel(0, 0, "#FF0000")
    canvas.set_pixel(1, 1, "#00FF00")
    canvas.mirror("vertical")
    assert canvas.get_pixel(3, 0) == "#FF0000FF"
    assert canvas.get_pixel(2, 1) == "#00FF00FF"


def test_mirror_horizontal_reflects_top_half_to_bottom():
    canvas = PixelCanvas(2, 4)
    canvas.set_pixel(0, 0, "#FF0000")
    canvas.mirror("horizontal")
    assert canvas.get_pixel(0, 3) == "#FF0000FF"


def test_mirror_rejects_bad_axis():
    canvas = PixelCanvas(2, 2)
    with pytest.raises(ValueError):
        canvas.mirror("diagonal")


def test_clear_resets_to_original_background():
    canvas = PixelCanvas(2, 2, background="#123456")
    canvas.set_pixel(0, 0, "#FFFFFF")
    canvas.clear()
    assert canvas.get_pixel(0, 0) == "#123456FF"


def test_set_palette_preassigns_indices_in_order():
    canvas = PixelCanvas(2, 2)
    canvas.palette.set_palette(["#FF0000", "#00FF00", "#0000FF"])
    palette = canvas.palette.as_dict()
    # index 0 is the background registered at construction time
    assert palette[1] == "#FF0000FF"
    assert palette[2] == "#00FF00FF"
    assert palette[3] == "#0000FFFF"


def test_to_grid_dict_matches_pixel_edits():
    canvas = PixelCanvas(2, 2)
    canvas.set_pixel(1, 0, "#FF0000")
    data = canvas.to_grid_dict()
    assert data["width"] == 2
    assert data["height"] == 2
    red_index = canvas.grid[0][1]
    assert data["rows"][0][1] == red_index
    assert data["palette"][red_index] == "#FF0000FF"


def test_to_image_and_png_bytes_round_trip():
    pytest.importorskip("PIL")
    canvas = PixelCanvas(3, 3)
    canvas.set_pixel(1, 1, "#FF0000")
    img = canvas.to_image()
    assert img.size == (3, 3)
    assert img.getpixel((1, 1)) == (255, 0, 0, 255)

    png = canvas.png_bytes(scale=4)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_export_png_writes_a_file(tmp_path):
    pytest.importorskip("PIL")
    canvas = PixelCanvas(2, 2)
    canvas.set_pixel(0, 0, "#FF0000")
    out = tmp_path / "sprite.png"
    canvas.export_png(out, scale=2)
    assert out.exists()

    from PIL import Image as PILImage

    with PILImage.open(out) as img:
        assert img.size == (4, 4)
