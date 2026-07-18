"""Scene-flow tests for the traffic report + location overlay (headless, dummy SDL).

Uses a real SceneManager and real scenes; a plain surface backend is enough since
we never flip a display — TrafficView just needs to allocate an SRCALPHA surface.
"""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
import pygame

pygame.init()
pygame.display.set_mode((1, 1))

import traffic
from engine.assets import AssetStore
from engine.input import InputState
from engine.scene import SceneManager
from state import RunState
from scenes.day_summary_scene import DaySummaryScene
from scenes.location_scene import LocationScene
from scenes.traffic_report_scene import TREND_PANEL, TrafficReportScene


class FakeGame:
    def __init__(self):
        self.scenes = SceneManager(self)
        self.assets = AssetStore()


def _run(day=2, seed=1234, park=True):
    traffic.reset_caches()
    run = RunState(day=day, seed=seed)
    traffic.ensure_history(run)
    if park:  # park somewhere real so scenes have a spot to describe
        g = traffic.load_graph()
        run.park_pos = traffic.snap_to_street(g, g.pos[0])[0]
    return run


def test_summary_opens_report_and_esc_returns_to_same_summary():
    game = FakeGame()
    run = _run(day=2)
    summary = DaySummaryScene(game, run)
    game.scenes.push(summary)

    summary.handle_input(InputState(keys={pygame.K_t}))  # 'T' opens the report
    assert len(game.scenes.stack) == 2
    report = game.scenes.current
    assert isinstance(report, TrafficReportScene)

    report.handle_input(InputState(keys={pygame.K_ESCAPE}))  # ESC pops
    assert len(game.scenes.stack) == 1
    assert game.scenes.current is summary  # same instance, snapshot intact


def test_report_defaults_day_to_run_day_and_switches_without_stack_change():
    game = FakeGame()
    run = _run(day=2)
    report = TrafficReportScene(game, run)
    game.scenes.push(report)
    assert report.day == run.day

    report.handle_input(InputState(keys={pygame.K_1}))  # first day chip
    assert report.day == report.data.days[0]
    assert len(game.scenes.stack) == 1  # day switch never touches the stack


def test_location_overlay_toggles_without_scene_change():
    game = FakeGame()
    run = _run(day=2)
    loc = LocationScene(game, run)
    game.scenes.push(loc)

    assert loc.traffic_on is False
    loc.handle_input(InputState(keys={pygame.K_t}))
    assert loc.traffic_on is True
    assert loc._tv is not None            # day 1 exists -> view built lazily
    assert len(game.scenes.stack) == 1    # toggle is not a scene transition


def test_location_overlay_day1_shows_today_forecast():
    game = FakeGame()
    run = _run(day=1)                      # no prior day to show
    loc = LocationScene(game, run)
    game.scenes.push(loc)

    loc.handle_input(InputState(keys={pygame.K_t}))
    assert loc.traffic_on is True
    assert loc._tv is not None             # deterministic forecast is available
    loc.render(pygame.Surface((800, 600)))  # must not raise


def test_location_schedule_controls_wrap_and_allow_invalid_duration():
    game = FakeGame()
    run = _run(day=1)
    loc = LocationScene(game, run)
    run.work_start_min = 23 * 60 + 30
    loc._adjust_start(30)
    assert run.work_start_min == 0
    run.work_duration_min = 60
    loc._adjust_duration(-30)
    assert run.work_duration_min == 60
    run.work_duration_min = 600
    loc._adjust_duration(30)
    assert run.work_duration_min == 630
    assert loc._shift_valid() is False


def test_two_ended_shift_slider_supports_overnight_hours():
    game = FakeGame()
    run = _run(day=1)
    run.work_start_min = 22 * 60
    run.work_duration_min = 10 * 60
    loc = LocationScene(game, run)

    loc._set_shift_handle("shift_end", loc._shift_handle_x(4 * 60))
    assert run.work_start_min == 22 * 60
    assert run.work_duration_min == 6 * 60

    loc._set_shift_handle("shift_start", loc._shift_handle_x(23 * 60))
    assert run.work_start_min == 23 * 60
    assert run.work_duration_min == 5 * 60


def test_slider_keeps_overlong_shift_visible_but_blocks_parking():
    game = FakeGame()
    run = _run(day=1)
    run.work_start_min = 8 * 60
    run.work_duration_min = 10 * 60
    loc = LocationScene(game, run)
    game.scenes.push(loc)

    loc._set_shift_handle("shift_end", loc._shift_handle_x(20 * 60))
    assert run.work_duration_min == 12 * 60
    assert loc._shift_valid() is False

    cash = run.cash
    loc._park()
    assert game.scenes.current is loc
    assert run.cash == cash
    assert "Invalid shift" in loc.msg

    loc._set_shift_handle("shift_end", loc._shift_handle_x(18 * 60))
    assert run.work_duration_min == 10 * 60
    assert loc._shift_valid() is True


def test_report_district_list_scrolls_and_click_selects_data():
    game = FakeGame()
    run = _run(day=2)
    report = TrafficReportScene(game, run)
    game.scenes.push(report)

    assert len(report._trend_rows()) == 6
    report.handle_input(InputState(
        mouse_pos=pygame.Rect(TREND_PANEL).center, wheel=-1
    ))
    assert report.hood_scroll == 1

    rect, hood_id = report._trend_rows()[-1]
    report.handle_input(InputState(
        mouse_pos=rect.center, mouse_pressed=(True, False, False)
    ))
    assert report.sel_hood == hood_id
    report.render(pygame.Surface((800, 600)))  # selected graphs/details render
