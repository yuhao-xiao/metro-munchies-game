"""Headless: construct entities, call systems, assert on components.

Systems never touch pygame.display, so these run without a video driver.
"""

import pygame

from engine import config
from engine.components import (
    Collider,
    Gravity,
    Grounded,
    PlayerControlled,
    Transform,
    Velocity,
)
from engine.entity import Entity
from engine.input import InputState
from engine.systems import (
    collision_x_system,
    collision_y_system,
    gravity_system,
    movement_x_system,
    movement_y_system,
    player_input_system,
)


def make_platform(x, y, w, h):
    return Entity().add(Transform(x, y)).add(Collider(w, h))


def make_mover(x, y, w, h):
    return Entity().add(Transform(x, y)).add(Velocity()).add(Collider(w, h)).add(Grounded())


def test_movement_x_and_y_apply_velocity_times_dt():
    e = Entity().add(Transform(0, 0)).add(Velocity(dx=100, dy=50))
    movement_x_system([e], 0.5)
    movement_y_system([e], 0.5)
    t = e.get(Transform)
    assert t.x == 50
    assert t.y == 25


def test_gravity_accelerates_downward_and_clamps_to_terminal_velocity():
    e = Entity().add(Velocity()).add(Gravity(scale=1.0))
    for _ in range(1000):
        gravity_system([e], 1 / 60)
    assert e.get(Velocity).dy == config.TERMINAL_VELOCITY


def test_gravity_ignores_entities_without_gravity_component():
    e = Entity().add(Velocity())
    gravity_system([e], 1 / 60)
    assert e.get(Velocity).dy == 0.0


def test_falling_mover_lands_on_platform_and_sets_grounded():
    platform = make_platform(0, 100, 100, 20)
    player = make_mover(0, 50, 20, 20)
    player.get(Velocity).dy = 60

    entities = [platform, player]
    movement_y_system(entities, 1.0)  # lands at y=110, overlapping the platform (100-120)
    collision_y_system(entities)

    t, v, g = player.get(Transform), player.get(Velocity), player.get(Grounded)
    assert t.y == 80  # snapped to sit exactly on top of the platform (100 - h=20)
    assert v.dy == 0
    assert g.on_ground is True


def test_moving_into_wall_stops_horizontal_velocity():
    wall = make_platform(100, 0, 20, 20)
    mover = make_mover(50, 0, 20, 20)
    mover.get(Velocity).dx = 60

    entities = [wall, mover]
    movement_x_system(entities, 1.0)  # lands at x=110, overlapping the wall (100-120)
    collision_x_system(entities)

    t, v = mover.get(Transform), mover.get(Velocity)
    assert t.x == 80  # snapped to sit just left of the wall (100 - w=20)
    assert v.dx == 0


def test_player_input_sets_horizontal_velocity_from_keys():
    e = Entity().add(Velocity()).add(PlayerControlled(move_speed=200, jump_speed=500))
    right = InputState(keys={pygame.K_RIGHT})
    player_input_system([e], right)
    assert e.get(Velocity).dx == 200

    left = InputState(keys={pygame.K_LEFT})
    player_input_system([e], left)
    assert e.get(Velocity).dx == -200


def test_player_jumps_only_when_grounded():
    e = (
        Entity()
        .add(Velocity())
        .add(Grounded(on_ground=False))
        .add(PlayerControlled(move_speed=200, jump_speed=500))
    )
    jump = InputState(keys={pygame.K_SPACE})

    player_input_system([e], jump)
    assert e.get(Velocity).dy == 0  # not grounded, no jump

    e.get(Grounded).on_ground = True
    player_input_system([e], jump)
    assert e.get(Velocity).dy == -500
