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
from scenes.traffic_report_scene import TrafficReportScene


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


def test_location_overlay_day1_empty_state_does_not_crash():
    game = FakeGame()
    run = _run(day=1)                      # no prior day to show
    loc = LocationScene(game, run)
    game.scenes.push(loc)

    loc.handle_input(InputState(keys={pygame.K_t}))
    assert loc.traffic_on is True
    assert loc._tv is None                 # nothing to visualize yet
    loc.render(pygame.Surface((800, 600)))  # must not raise
