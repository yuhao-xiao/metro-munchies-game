"""Headless tests for the map camera (pan/zoom/clamp) and the live-map hotkey."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
import pygame

pygame.init()
pygame.display.set_mode((1, 1))

import map_view as mv
import traffic
from engine.assets import AssetStore
from engine.input import InputState
from engine.scene import SceneManager
from state import RunState


class FakeGame:
    def __init__(self):
        self.scenes = SceneManager(self)
        self.assets = AssetStore()


VP = (0, 0, 400, 300)
WORLD = (1400, 764)


def test_transform_roundtrips_world_and_screen():
    cam = mv.Camera(VP, WORLD)
    for wx, wy in ((0, 0), (700, 382), (1399, 763)):
        sx, sy = cam.world_to_screen(wx, wy)
        bx, by = cam.screen_to_world(sx, sy)
        assert abs(bx - wx) < 1e-6 and abs(by - wy) < 1e-6


def test_zoom_is_clamped_between_fit_and_max():
    cam = mv.Camera(VP, WORLD, max_zoom_mult=3.0)
    assert abs(cam.zoom - cam.fit_zoom) < 1e-9
    for _ in range(20):
        cam.zoom_by(2.0)
    assert cam.zoom <= cam.max_zoom + 1e-9
    for _ in range(40):
        cam.zoom_by(0.5)
    assert cam.zoom >= cam.min_zoom - 1e-9


def test_zoom_keeps_the_focal_point_stationary():
    cam = mv.Camera(VP, WORLD, max_zoom_mult=4.0)
    cam.zoom_by(2.0)  # off the min so panning/zooming has room
    focus = (120, 90)
    before = cam.screen_to_world(*focus)
    cam.zoom_by(1.5, focus)
    after = cam.screen_to_world(*focus)
    assert abs(after[0] - before[0]) < 1.0 and abs(after[1] - before[1]) < 1.0


def test_pan_is_clamped_to_the_world():
    cam = mv.Camera(VP, WORLD)
    cam.zoom_by(3.0)
    for _ in range(200):
        cam.pan(-500, -500)   # shove far past the bottom-right corner
    halfw = cam.vp.w / (2 * cam.zoom)
    halfh = cam.vp.h / (2 * cam.zoom)
    assert cam.cx <= WORLD[0] - halfw + 1e-6
    assert cam.cy <= WORLD[1] - halfh + 1e-6


def test_focus_frames_a_bbox_inside_the_viewport():
    cam = mv.Camera(VP, WORLD)
    bbox = (400, 300, 700, 600)
    cam.focus(bbox)
    for wx, wy in ((bbox[0], bbox[1]), (bbox[2], bbox[3])):
        sx, sy = cam.world_to_screen(wx, wy)
        assert cam.vp.x - 1 <= sx <= cam.vp.right + 1
        assert cam.vp.y - 1 <= sy <= cam.vp.bottom + 1


def test_world_size_matches_the_map_asset():
    traffic.reset_caches()
    assert mv.world_size() == WORLD


def test_service_scene_m_key_opens_live_map():
    from scenes.map_scene import MapViewScene
    from scenes.service_scene import ServiceScene

    traffic.reset_caches()
    run = RunState(day=1, seed=1234)
    traffic.ensure_history(run)
    run.park_pos = traffic.snap_to_street(traffic.load_graph(), (490, 388))[0]
    game = FakeGame()
    svc = ServiceScene(game, run)
    game.scenes.push(svc)

    svc.handle_input(InputState(keys={pygame.K_m}))
    assert len(game.scenes.stack) == 2
    live = game.scenes.current
    assert isinstance(live, MapViewScene)

    # regression: the still-held M that opened it must not close it again
    # (that produced an open/close flicker every frame)
    for _ in range(5):
        live.handle_input(InputState(keys={pygame.K_m}))
    assert game.scenes.current is live, "overlay closed while M was still held"

    live.handle_input(InputState())                          # release arms the close keys
    live.handle_input(InputState(keys={pygame.K_ESCAPE}))
    assert game.scenes.current is svc  # back to the rush, same instance


def test_live_map_only_shows_traffic_up_to_now():
    from scenes.map_scene import MapViewScene
    from scenes.service_scene import ServiceScene

    traffic.reset_caches()
    run = RunState(day=1, seed=1234)
    traffic.ensure_history(run)
    run.park_pos = traffic.snap_to_street(traffic.load_graph(), (490, 388))[0]
    game = FakeGame()
    svc = ServiceScene(game, run)
    game.scenes.push(svc)
    svc.elapsed = svc.shift_len / 2          # mid-shift

    svc.handle_input(InputState(keys={pygame.K_m}))
    live = game.scenes.current
    assert isinstance(live, MapViewScene)
    sc = live.view.scrubber
    now = sc.max_f
    assert now is not None and sc.bucket_f == now   # opens at "now"
    clock_day, clock_min = traffic.shift_clock(
        run.day, run.work_start_min, run.work_duration_min, svc.elapsed
    )
    assert live.day == clock_day
    assert now == traffic.minute_bucket(clock_min)

    elapsed = svc.elapsed
    for _ in range(60):
        live.update(1 / 60)
    assert svc.elapsed > elapsed                 # service does not pause under map
    _, current_min = traffic.shift_clock(
        run.day, run.work_start_min, run.work_duration_min, svc.elapsed
    )
    assert sc.bucket_f == current_min / traffic.BUCKET_MIN
    assert sc.max_f == sc.bucket_f
    assert sc.playing is False


def test_live_map_reopens_after_closing():
    from scenes.map_scene import MapViewScene
    from scenes.service_scene import ServiceScene

    traffic.reset_caches()
    run = RunState(day=1, seed=1234)
    traffic.ensure_history(run)
    run.park_pos = traffic.snap_to_street(traffic.load_graph(), (490, 388))[0]
    game = FakeGame()
    svc = ServiceScene(game, run)
    game.scenes.push(svc)

    for _ in range(2):
        svc.handle_input(InputState(keys={pygame.K_m}))      # open
        live = game.scenes.current
        assert isinstance(live, MapViewScene)
        live.handle_input(InputState())                      # arm
        live.handle_input(InputState(keys={pygame.K_m}))     # close
        assert game.scenes.current is svc
        svc.handle_input(InputState())                       # release before next press


def test_shift_can_finish_while_live_map_is_open():
    from scenes.day_summary_scene import DaySummaryScene
    from scenes.service_scene import ServiceScene

    traffic.reset_caches()
    run = RunState(day=1, seed=1234)
    traffic.ensure_history(run)
    run.park_pos = traffic.snap_to_street(traffic.load_graph(), (490, 388))[0]
    game = FakeGame()
    svc = ServiceScene(game, run)
    game.scenes.push(svc)
    svc.handle_input(InputState(keys={pygame.K_m}))
    live = game.scenes.current

    svc._spawns = []
    svc.elapsed = svc.shift_len
    live.update(1 / 60)

    assert len(game.scenes.stack) == 1
    assert isinstance(game.scenes.current, DaySummaryScene)
