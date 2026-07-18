"""Headless tests for the food-truck service systems (M1)."""

import math

import pygame

from engine.components import Customer, Facing, MoveTarget, Station, TopDownControlled, Transform, Velocity
from engine.entity import Entity
from engine.input import InputState
from engine.systems import (
    cooking_system, facing_system, move_target_system, patience_system, topdown_input_system,
)


def _customer(state="waiting", patience=10.0):
    return Entity().add(Customer(
        archetype="customer_student", patience_max=patience, patience_left=patience,
        budget=7.0, tip_rate=0.05, preferred_cuisine="burger", order_recipe="burger",
        state=state,
    ))


def test_topdown_input_moves_four_directions_and_normalizes_diagonals():
    e = Entity().add(Velocity()).add(TopDownControlled(move_speed=100))

    topdown_input_system([e], InputState(keys={pygame.K_d}))
    assert e.get(Velocity).dx == 100 and e.get(Velocity).dy == 0

    topdown_input_system([e], InputState(keys={pygame.K_w}))
    assert e.get(Velocity).dy == -100 and e.get(Velocity).dx == 0

    # diagonal is normalized so it isn't sqrt(2) faster
    topdown_input_system([e], InputState(keys={pygame.K_d, pygame.K_s}))
    v = e.get(Velocity)
    assert math.isclose(math.hypot(v.dx, v.dy), 100, rel_tol=1e-6)
    assert math.isclose(v.dx, v.dy, rel_tol=1e-6)


def test_topdown_input_has_no_jump_or_gravity():
    # up/down are movement, never a one-shot jump: holding W just sets steady dy
    e = Entity().add(Velocity()).add(TopDownControlled(move_speed=100))
    topdown_input_system([e], InputState(keys={pygame.K_UP}))
    assert e.get(Velocity).dy == -100
    topdown_input_system([e], InputState(keys=set()))
    assert e.get(Velocity).dy == 0  # releasing stops immediately, no residual velocity


def test_facing_tracks_horizontal_movement_and_keeps_direction_while_vertical():
    e = Entity().add(Velocity(dx=-100)).add(Facing())
    facing_system([e])
    assert e.get(Facing).left is True

    e.get(Velocity).dx, e.get(Velocity).dy = 0, -100
    facing_system([e])
    assert e.get(Facing).left is True

    e.get(Velocity).dx = 100
    facing_system([e])
    assert e.get(Facing).left is False


def test_move_target_steers_toward_then_arrives_and_stops():
    e = Entity().add(Transform(0, 0)).add(Velocity()).add(MoveTarget(100, 0, speed=50))
    move_target_system([e], 0.1)
    assert e.get(Velocity).dx == 50 and e.get(MoveTarget).arrived is False

    e.get(Transform).x = 99.9  # essentially on target
    move_target_system([e], 0.1)
    mt, v, t = e.get(MoveTarget), e.get(Velocity), e.get(Transform)
    assert mt.arrived is True
    assert v.dx == 0 and v.dy == 0
    assert t.x == 100  # snapped exactly onto the target


def test_patience_ticks_down_and_flips_waiting_customer_to_leaving():
    c = _customer(state="waiting", patience=1.0)
    patience_system([c], 0.4)
    assert math.isclose(c.get(Customer).patience_left, 0.6)
    assert c.get(Customer).state == "waiting"
    patience_system([c], 1.0)
    assert c.get(Customer).patience_left == 0.0
    assert c.get(Customer).state == "leaving"


def test_patience_ignores_customers_not_waiting():
    c = _customer(state="approaching", patience=5.0)
    patience_system([c], 2.0)
    assert c.get(Customer).patience_left == 5.0  # not yet at the window


def test_patience_keeps_ticking_after_order_is_taken():
    c = _customer(state="ordered", patience=1.0)
    patience_system([c], 0.4)
    assert math.isclose(c.get(Customer).patience_left, 0.6)
    patience_system([c], 1.0)
    assert c.get(Customer).state == "leaving"  # gave up waiting for the food


def test_patience_wears_down_3x_slower_for_the_customer_being_haggled_with():
    c = _customer(state="ordered", patience=1.0)
    other = _customer(state="waiting", patience=1.0)
    patience_system([c, other], 0.3, slowed=c)
    assert math.isclose(c.get(Customer).patience_left, 0.9)  # 0.3 / 3
    assert math.isclose(other.get(Customer).patience_left, 0.7)  # untouched, full rate


def test_cooking_counts_down_prep_and_marks_ready_at_zero():
    st = Entity().add(Station("grill", recipe_id="burger", prep_left=1.0))
    cooking_system([st], 0.6)
    assert math.isclose(st.get(Station).prep_left, 0.4)
    cooking_system([st], 1.0)
    s = st.get(Station)
    assert s.prep_left == 0.0 and s.recipe_id == "burger"  # ready to plate, not cleared


def test_cooking_ignores_idle_stations():
    st = Entity().add(Station("grill"))
    cooking_system([st], 1.0)
    assert st.get(Station).prep_left == 0.0
