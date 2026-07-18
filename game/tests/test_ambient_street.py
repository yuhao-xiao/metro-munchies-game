"""Headless tests for ambient street life (passersby)."""

import math

import ambient_street
from scenes import supply_scene as ss


def _lanes():
    return ambient_street.supply_lanes(
        tile=ss.TILE,
        cols=ss.COLS,
        rows=ss.ROWS,
        avenue_rows=ss.AVENUE_ROWS,
        street_cols=ss.STREET_COLS,
        corp_front_y=ss.CORP_BASE_Y + 58,
        local_front_y=ss.LOCAL_BASE_Y - 58,
        truck_apron_y=ss.TRUCK_BASE_Y - 72,
    )


def test_supply_lanes_include_walk_paths():
    walk = _lanes()
    assert len(walk) >= 4


def test_street_life_spawns_passers():
    walk = _lanes()
    life = ambient_street.StreetLife(walk, seed=1, max_passers=6)
    assert len(life.actors) == 6


def test_default_passer_count():
    walk = _lanes()
    life = ambient_street.StreetLife(walk, seed=1)
    assert len(life.actors) == 28


def test_street_life_moves_actors_along_lanes():
    walk = _lanes()
    life = ambient_street.StreetLife(walk, seed=2, max_passers=1)
    actor = life.actors[0]
    actor["dist"] = 0.0
    before = next(life.positions())[1]
    life.update(0.5)
    after = next(life.positions())[1]
    assert before != after


def test_respawned_passers_start_at_lane_entry():
    walk = ambient_street.service_lanes(800, queue_y=486, sidewalk_top=468)
    life = ambient_street.StreetLife(walk, seed=5, max_passers=1)
    life.actors[0]["dist"] = life.actors[0]["length"]
    life.update(0.01)
    actor = life.actors[0]
    assert actor["dist"] == 0.0
    x, y = ambient_street._lerp(actor["start"], actor["end"], 0.0)
    assert x <= 0 or x >= 800


def test_street_life_respawns_after_leaving_lane():
    walk = _lanes()
    life = ambient_street.StreetLife(walk, seed=3, max_passers=1)
    actor = life.actors[0]
    actor["dist"] = actor["length"] - 1.0
    life.update(2.0)
    assert len(life.actors) == 1
    assert life.actors[0]["dist"] < life.actors[0]["length"]


def test_positions_sort_key_is_monotonic_with_progress():
    walk = _lanes()
    life = ambient_street.StreetLife(walk, seed=4, max_passers=1)
    actor = life.actors[0]
    actor["dist"] = 0.0
    y0 = next(life.positions())[0]
    actor["dist"] = actor["length"] * 0.5
    y1 = next(life.positions())[0]
    if not math.isclose(actor["start"][1], actor["end"][1], abs_tol=0.1):
        assert y0 != y1


def test_supply_walk_lanes_stay_off_the_avenue():
    walk = _lanes()
    road_y = 8 * ss.TILE + ss.TILE / 2
    for lane in walk:
        if lane[0][0] == lane[1][0]:  # vertical
            continue
        y = lane[0][1]
        assert abs(y - road_y) > ss.TILE * 0.4, f"walk lane y={y} is on the avenue"


def test_service_lanes_place_front_sidewalk():
    walk = ambient_street.service_lanes(800, queue_y=486, sidewalk_top=468)
    assert len(walk) == 1
    assert walk[0][0][0] < 0
    assert walk[0][1][0] > 800
    assert walk[0][0][1] + 22 > 486  # feet in front of queue centre
    assert walk[0][0][1] + 22 < 540  # feet above HUD bar


def test_passers_walk_faster_than_before():
    walk = ambient_street.service_lanes(800, queue_y=486, sidewalk_top=468)
    life = ambient_street.StreetLife(walk, seed=1, max_passers=1)
    assert life.actors[0]["speed"] >= 85.0


def test_service_scene_renders_passerby_sprites_on_street():
    import os
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    import pygame
    pygame.init()
    from engine.core import Game
    from engine import config
    from scenes.service_scene import ServiceScene
    from state import RunState

    scene = ServiceScene(Game(), RunState(day=1, seed=42))
    for _ in range(180):
        scene.update(1 / 60)
    surf = pygame.Surface((config.SCREEN_W, config.SCREEN_H))
    scene.render(surf)
    seen = 0
    for feet_y, x, y, sprite, flip_x in scene.street_life.positions():
        sx, sy = int(x), int(y)
        if not (0 <= sx < config.SCREEN_W and 468 <= sy < 540):
            continue
        body = surf.get_at((sx, max(468, sy - 10)))[:3]
        if body[0] > 80 or body[1] > 70:
            seen += 1
    assert seen >= 4


def test_supply_scene_renders_passerby_sprites_on_screen():
    import os
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    import pygame
    pygame.init()
    from engine.core import Game
    from engine import config
    from scenes.supply_scene import SupplyScene
    from state import RunState

    scene = SupplyScene(Game(), RunState(day=1, seed=42))
    for _ in range(180):
        scene.update(1 / 60)
    surf = pygame.Surface((config.SCREEN_W, config.SCREEN_H))
    scene.render(surf)
    seen = 0
    for feet_y, wx, wy, sprite, flip_x in scene.street_life.positions():
        sx, sy = scene._w2s(wx, wy)
        if not (0 <= sx < config.SCREEN_W and 0 <= sy < 540):
            continue
        body = surf.get_at((sx, max(0, sy - 10)))[:3]
        if body[0] > 80 or body[1] > 70:
            seen += 1
    assert seen >= 5
