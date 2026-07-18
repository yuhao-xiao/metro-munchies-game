"""Headless tests for the supply-market tile map + follow camera.

The camera math is pure (no display); ``draw_tilemap`` and the SupplyScene
integration case need a dummy video driver, so we init one like the other view
tests do.
"""

import os
from types import SimpleNamespace

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
import pygame

pygame.init()
pygame.display.set_mode((1, 1))

import tilemap as tm
from engine.assets import AssetStore
from engine.components import Collider, Transform
from engine.input import InputState
from engine.scene import SceneManager
from state import RunState


class FakeGame:
    def __init__(self):
        self.scenes = SceneManager(self)
        self.assets = AssetStore()


# --------------------------------------------------------------------------- #
# Camera math (pure)
# --------------------------------------------------------------------------- #
def test_world_screen_roundtrips():
    cam = tm.Camera(800, 600, 1600, 1200)
    cam.center_on(700, 500)
    for wx, wy in ((0, 0), (700, 500), (1599, 1199)):
        sx, sy = cam.world_to_screen(wx, wy)
        bx, by = cam.screen_to_world(sx, sy)
        assert abs(bx - wx) < 1e-9 and abs(by - wy) < 1e-9


def test_center_on_keeps_target_in_the_middle_of_a_big_world():
    cam = tm.Camera(800, 600, 1600, 1200)
    cam.center_on(700, 500)
    sx, sy = cam.world_to_screen(700, 500)
    assert abs(sx - 400) < 1e-9 and abs(sy - 300) < 1e-9


def test_center_on_is_clamped_to_world_edges():
    cam = tm.Camera(800, 600, 1600, 1200)
    cam.center_on(-999, -999)          # shove past the top-left
    assert cam.x == 0.0 and cam.y == 0.0
    cam.center_on(99999, 99999)        # shove past the bottom-right
    assert cam.x == 1600 - 800 and cam.y == 1200 - 600


def test_a_world_smaller_than_the_view_is_centred():
    cam = tm.Camera(800, 600, 400, 300)
    cam.center_on(200, 150)
    # the whole world sits centred, so its top-left maps to a positive screen pos
    assert cam.x == (400 - 800) / 2 and cam.y == (300 - 600) / 2
    sx, sy = cam.world_to_screen(0, 0)
    assert sx == 200 and sy == 150


def test_visible_tile_range_covers_the_view():
    cam = tm.Camera(800, 600, 2048, 2048)
    cam.center_on(1000, 1000)
    col0, row0, col1, row1 = cam.visible_tile_range(64)
    # top-left of the view falls inside [col0, row0] tile
    assert col0 * 64 <= cam.x < (col0 + 1) * 64
    assert row0 * 64 <= cam.y < (row0 + 1) * 64
    # the range is wide/tall enough to cover the whole viewport
    assert (col1 - col0) * 64 >= cam.view_w
    assert (row1 - row0) * 64 >= cam.view_h


# --------------------------------------------------------------------------- #
# TileMap
# --------------------------------------------------------------------------- #
def test_tilemap_dimensions_derive_from_the_grid():
    grid = [["a", "b", "c"], ["d", "e", "f"]]
    t = tm.TileMap(grid, tile_size=64)
    assert (t.rows, t.cols) == (2, 3)
    assert (t.world_w, t.world_h) == (3 * 64, 2 * 64)


def test_draw_tilemap_only_blits_visible_tiles():
    # a 40x40 tile world at 64px = 2560px square, far bigger than the view
    grid = [[f"{r}_{c}" for c in range(40)] for r in range(40)]
    t = tm.TileMap(grid, tile_size=64)
    cam = tm.Camera(800, 600, t.world_w, t.world_h)
    cam.center_on(1280, 1280)

    surface = pygame.Surface((800, 600))
    tile = pygame.Surface((64, 64))
    drawn = []

    def image_for(key):
        drawn.append(key)
        return tile

    tm.draw_tilemap(surface, t, cam, image_for)
    # a full 40x40 map is 1600 tiles; the view only needs a small patch
    assert 0 < len(drawn) < 250
    col0, row0, col1, row1 = cam.visible_tile_range(64)
    expected = (min(col1, t.cols) - col0) * (min(row1, t.rows) - row0)
    assert len(drawn) == expected


# --------------------------------------------------------------------------- #
# SupplyScene integration: the market scrolls and stays inside its world
# --------------------------------------------------------------------------- #
def test_supply_market_world_is_larger_than_the_screen():
    from engine import config
    from scenes import supply_scene as ss

    assert ss.WORLD_W > config.SCREEN_W or ss.WORLD_H > config.SCREEN_H


def test_filler_buildings_spawn_with_solid_colliders():
    from scenes.supply_scene import SupplyScene

    scene = SupplyScene(FakeGame(), SimpleNamespace(day=1))

    assert scene.filler_buildings
    assert all(building in scene.entities for building, _ in scene.filler_buildings)
    assert all(building.get(Collider) is not None for building, _ in scene.filler_buildings)
    assert all(building.get(Collider).solid for building, _ in scene.filler_buildings)


def test_camera_follows_the_chef_and_clamps_to_the_world():
    from scenes import supply_scene as ss
    from scenes.supply_scene import SupplyScene

    run = RunState(day=1, seed=1, location_id="midtown_plaza")
    scene = SupplyScene(FakeGame(), run)

    start_x = scene.camera.x
    right = InputState(keys={pygame.K_d})
    for _ in range(600):                      # walk right into the wall
        scene.on_input(right)
        scene.update(1 / 60)
        scene.prev_input = right

    assert scene.camera.x > start_x           # the view scrolled to follow
    assert 0.0 <= scene.camera.x <= scene.camera.world_w - scene.camera.view_w
    # the chef stopped at the interior wall rather than leaving the world
    player_t = scene.player.get(Transform)
    assert player_t.x + 40 <= ss.MARKET_INTERIOR.right
