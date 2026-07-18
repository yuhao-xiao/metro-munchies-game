"""Headless tests for the ui.py chart/color helpers (pure math only)."""

import pygame

import ui


class FakeFont:
    def size(self, s):
        return (len(s) * 10, 10)


def _luma(c):
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def test_lerp_color_endpoints_and_midpoint():
    assert ui.lerp_color((0, 0, 0), (10, 20, 30), 0.0) == (0, 0, 0)
    assert ui.lerp_color((0, 0, 0), (10, 20, 30), 1.0) == (10, 20, 30)
    assert ui.lerp_color((0, 0, 0), (10, 20, 30), 0.5) == (5, 10, 15)
    assert ui.lerp_color((0, 0, 0), (10, 20, 30), 2.0) == (10, 20, 30)  # clamped


def test_heat_color_quantized_and_endpoints():
    assert ui.heat_color(0.0) == ui.PANEL_HI
    assert ui.heat_color(1.0) == ui.WHITE
    bands = {ui.heat_color(i / 100) for i in range(101)}
    assert len(bands) == ui._HEAT_BANDS  # exactly N discrete bands


def test_heat_color_luma_monotonic():
    lumas = [_luma(ui.heat_color(i / 31)) for i in range(32)]
    for a, b in zip(lumas, lumas[1:]):
        assert b >= a - 1e-9, "heat ramp must not decrease in brightness"


def test_series_to_points_maps_extremes_to_rect_edges():
    rect = pygame.Rect(0, 0, 100, 50)
    pts = ui.series_to_points(rect, [0, 10], vmax=10)
    assert pts[0][1] == rect.bottom          # zero -> baseline
    assert pts[1][1] == rect.bottom - 50     # max -> top
    assert pts[0][0] == rect.x and pts[-1][0] == rect.right


def test_series_to_bar_rects_fit_and_min_height():
    rect = pygame.Rect(10, 10, 96, 40)
    rects = ui.series_to_bar_rects(rect, [0, 5, 10], vmax=10, gap=1)
    assert len(rects) == 3
    for r in rects:
        assert r.height >= 1
        assert r.bottom == rect.bottom
        assert rect.x <= r.x and r.right <= rect.right + 1
    assert rects[2].height == 40  # the max-value bar fills the height


def test_wrap_text_lines_keeps_lines_within_width():
    font = FakeFont()
    lines = ui.wrap_text_lines(
        "Elena is cheerful but holds close to every penny on longer bakery orders",
        font,
        max_width=120,
    )
    assert len(lines) > 1
    assert all(font.size(line)[0] <= 120 for line in lines)


def test_wrap_text_lines_splits_words_that_are_too_long():
    font = FakeFont()
    lines = ui.wrap_text_lines("supercalifragilistic", font, max_width=50)
    assert len(lines) > 1
    assert all(font.size(line)[0] <= 50 for line in lines)


def test_clipped_text_preserves_right_side_of_input():
    font = FakeFont()
    clipped = ui.clipped_text("how about 0.25? im a regular customer", font, max_width=160)
    assert clipped.startswith("...")
    assert clipped.endswith("customer")
    assert font.size(clipped)[0] <= 160
