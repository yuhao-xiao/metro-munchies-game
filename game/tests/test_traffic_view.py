"""Headless tests for traffic_view widgets: geometry, scrubber, dots, normalization."""

import random
import types

import pygame

import traffic_view as tv
from state import DayTraffic


# --- pure polyline geometry ---
def test_polyline_cumlens_and_point_along():
    poly = [(0, 0), (10, 0), (10, 10)]
    cl = tv.polyline_cumlens(poly)
    assert cl == [0.0, 10.0, 20.0]
    assert tv.point_along(poly, cl, 0) == (0, 0)
    assert tv.point_along(poly, cl, 20) == (10, 10)
    assert tv.point_along(poly, cl, 5) == (5, 0)      # mid first segment
    assert tv.point_along(poly, cl, 15) == (10, 5)    # mid second segment
    assert tv.point_along(poly, cl, 99) == (10, 10)   # clamp past end


# --- scrubber ---
def test_scrubber_advances_and_loops():
    s = tv.Scrubber(48, playing=True, speed=10.0)
    s.step(1.0)
    assert abs(s.bucket_f - 10.0) < 1e-9
    s.bucket_f = 47.5
    s.step(1.0)  # 57.5 % 48
    assert s.bucket_f < 48 and s.bucket_f < 47.5


def test_scrubber_paused_and_dragging_hold():
    s = tv.Scrubber(48, playing=False)
    s.bucket_f = 5.0
    s.step(1.0)
    assert s.bucket_f == 5.0
    s.playing = True
    s.dragging = True
    s.step(1.0)
    assert s.bucket_f == 5.0


def test_scrubber_seek_and_nudge_clamp():
    s = tv.Scrubber(48)
    s.seek_frac(1.5)
    assert s.bucket_f == 47
    s.seek_frac(-1)
    assert s.bucket_f == 0
    s.bucket_f = 5.4
    s.nudge(1)
    assert s.playing is False and s.bucket_f == 6


def test_scrubber_max_f_caps_playback_at_now():
    s = tv.Scrubber(48, playing=True, speed=10.0, max_f=20.0)
    s.bucket_f = 18.0
    s.step(1.0)                      # would reach 28; must stop at "now"
    assert s.bucket_f == 20.0
    assert s.playing is False        # replay caught up, holds
    s.seek_frac(1.0)                 # dragging to the future clamps too
    assert s.bucket_f == 20.0
    s.bucket_f = 19.0
    s.nudge(5)
    assert s.bucket_f == 20.0


# --- data adapter normalization ---
def _daytraffic(day, e0_b0):
    # 2 edges, 4 buckets
    flows = [[[0.0, 0.0], [0.0, 0.0]] for _ in range(tv.NUM_BUCKETS)]
    flows[0][0] = [e0_b0, 0.0]
    foot = {"x": {"total": e0_b0, "window": e0_b0, "by_bucket": [0.0] * tv.NUM_BUCKETS}}
    return DayTraffic(day=day, weather="sunny", events=[], flows=flows, hood_foot=foot)


def test_norm_is_global_across_days():
    graph = types.SimpleNamespace(edges=[(0, 1), (1, 2)])
    hist = {1: _daytraffic(1, 50.0), 2: _daytraffic(2, 200.0)}
    data = tv.TrafficData(graph, hist)
    # same raw flow on the same edge yields the same intensity regardless of day
    i1 = data.edge_intensity(1, 0.0)[0]
    hist[2].flows[0][0] = [50.0, 0.0]
    i2 = data.edge_intensity(2, 0.0)[0]
    assert abs(i1 - i2) < 1e-9


# --- dot field ---
class _FakeData:
    def __init__(self, total):
        self.graph = types.SimpleNamespace(
            polylines=[[(0, 0), (100, 0)], [(0, 50), (100, 50)]],
            edges=[(0, 1), (2, 3)])
        self.peak_total = 100.0
        self._total = total

    def total_at(self, day, bucket):
        return self._total

    def sample(self, day, bucket, k, rng):
        return [(0, True)] * k  # always the busy edge


def test_dotfield_target_scales_with_flow_and_caps():
    data = _FakeData(total=100.0)
    field = tv.DotField(data, seed=1, max_dots=20)
    for _ in range(60):  # let it fill toward target
        field.update(1 / 60, day=1, bucket_f=0.0)
    assert len(field.dots) <= 20
    assert len(field.dots) >= 15  # near the (max) target


def test_dotfield_converges_down_when_flow_drops():
    data = _FakeData(total=100.0)
    field = tv.DotField(data, seed=1, max_dots=20)
    for _ in range(60):
        field.update(1 / 60, day=1, bucket_f=0.0)
    high = len([d for d in field.dots if not d["fading"]])
    data._total = 10.0  # flow collapses -> target ~2
    for _ in range(60):
        field.update(1 / 60, day=1, bucket_f=0.0)
    active = len([d for d in field.dots if not d["fading"]])
    assert active < high


def test_dotfield_snapshot_populates_instantly():
    data = _FakeData(total=100.0)
    field = tv.DotField(data, seed=1, max_dots=20)
    field.snapshot(day=1, bucket=0)
    assert len(field.dots) == 20     # a still of that moment, no warm-up needed


# --- TrafficView: pedestrians only move while playback time moves ---
def _positions(view):
    return [(round(x, 4), round(y, 4)) for x, y, _ in view.dots.positions()]


def test_trafficview_dots_freeze_while_paused_and_move_while_playing():
    data = _FakeData(total=100.0)
    view = tv.TrafficView(data, day=1, seed=3)
    view.scrubber.playing = False
    before = _positions(view)
    assert before                     # snapshot filled the streets immediately
    for _ in range(30):
        view.update(1 / 60)
    assert _positions(view) == before, "paused time must freeze the pedestrians"

    view.scrubber.playing = True
    for _ in range(30):
        view.update(1 / 60)
    assert _positions(view) != before, "playing time must move the pedestrians"


def test_trafficview_scrub_while_paused_swaps_in_new_still():
    data = _FakeData(total=100.0)
    view = tv.TrafficView(data, day=1, seed=3)
    view.scrubber.playing = False
    view.update(1 / 60)
    before = _positions(view)
    view.scrubber.bucket_f = 2.0      # jump the clock while frozen
    view.update(1 / 60)
    after = _positions(view)
    assert after and after != before  # new moment, new still — still frozen
    for _ in range(10):
        view.update(1 / 60)
    assert _positions(view) == after


def test_trafficview_external_live_clock_moves_dots_and_heat_time():
    data = _FakeData(total=100.0)
    view = tv.TrafficView(data, day=1, seed=3)
    before = _positions(view)
    for i in range(30):
        view.follow(day=1, bucket_f=10.0 + i / 30, dt=1 / 60)
    assert _positions(view) != before
    assert view.scrubber.bucket_f > 10.0
    assert view.scrubber.max_f == view.scrubber.bucket_f


def test_active_event_marker_renders_and_inactive_marker_disappears():
    pygame.font.init()

    class Assets:
        def font(self, size):
            return pygame.font.Font(None, size)

    surface = pygame.Surface((240, 180), pygame.SRCALPHA)
    event = {
        "id": "fair",
        "type": "zone_surge",
        "pos": [100, 80],
        "label": "Street fair",
        "marker": "boost",
        "radius": 40,
        "start_abs_min": 60,
        "end_abs_min": 120,
    }
    tv.draw_event_markers(surface, Assets(), [event], (1.0, 0, 0),
                          day=1, minute_of_day=90, t=0.0)
    assert surface.get_bounding_rect().width > 0

    surface.fill((0, 0, 0, 0))
    tv.draw_event_markers(surface, Assets(), [event], (1.0, 0, 0),
                          day=1, minute_of_day=120, t=0.0)
    assert surface.get_bounding_rect().width == 0
