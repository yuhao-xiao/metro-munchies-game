"""Pure functions: (entities, dt) -> None, mutating components in place.

Systems never touch pygame.display or a Surface — game rules stay testable
headless. Movement is split into an x-pass and a y-pass (each followed by its
own collision resolution) rather than one combined step, which is the
standard trick to avoid corner-tunneling in AABB platformers.
"""

import math

import pygame

from engine import config
from engine.components import (
    Collider,
    Customer,
    Facing,
    Gravity,
    Grounded,
    MoveTarget,
    PlayerControlled,
    Station,
    TopDownControlled,
    Transform,
    Velocity,
)
from engine.input import InputState


def _rect(t: Transform, c: Collider) -> pygame.Rect:
    return pygame.Rect(int(t.x), int(t.y), int(c.w), int(c.h))


def player_input_system(entities: list, input_state: InputState) -> None:
    for e in entities:
        pc, v = e.get(PlayerControlled), e.get(Velocity)
        if not pc or not v:
            continue
        v.dx = 0.0
        if input_state.is_down(pygame.K_LEFT) or input_state.is_down(pygame.K_a):
            v.dx -= pc.move_speed
        if input_state.is_down(pygame.K_RIGHT) or input_state.is_down(pygame.K_d):
            v.dx += pc.move_speed

        grounded = e.get(Grounded)
        jump_pressed = (
            input_state.is_down(pygame.K_SPACE)
            or input_state.is_down(pygame.K_UP)
            or input_state.is_down(pygame.K_w)
        )
        if jump_pressed and grounded and grounded.on_ground:
            v.dy = -pc.jump_speed


def topdown_input_system(entities: list, input_state: InputState) -> None:
    """4-directional control for the chef inside the truck — no gravity, no jump.

    Runs instead of player_input_system/gravity_system in the service scene; the
    existing movement_x -> collision_x -> movement_y -> collision_y chain then
    resolves walls/stations unchanged.
    """
    for e in entities:
        tc, v = e.get(TopDownControlled), e.get(Velocity)
        if not tc or not v:
            continue
        dx = dy = 0.0
        if input_state.is_down(pygame.K_LEFT) or input_state.is_down(pygame.K_a):
            dx -= 1.0
        if input_state.is_down(pygame.K_RIGHT) or input_state.is_down(pygame.K_d):
            dx += 1.0
        if input_state.is_down(pygame.K_UP) or input_state.is_down(pygame.K_w):
            dy -= 1.0
        if input_state.is_down(pygame.K_DOWN) or input_state.is_down(pygame.K_s):
            dy += 1.0
        if dx and dy:  # normalize diagonals so they aren't faster
            inv = 1.0 / math.sqrt(2.0)
            dx *= inv
            dy *= inv
        v.dx = dx * tc.move_speed
        v.dy = dy * tc.move_speed


def facing_system(entities: list) -> None:
    """Record each character's latest horizontal movement direction."""
    for e in entities:
        facing, velocity = e.get(Facing), e.get(Velocity)
        if facing and velocity and velocity.dx:
            facing.left = velocity.dx < 0


def move_target_system(entities: list, dt: float) -> None:
    """Steer entities toward their MoveTarget (customers walking to a queue slot
    or off-screen); set arrived and stop once within reach."""
    for e in entities:
        mt, t, v = e.get(MoveTarget), e.get(Transform), e.get(Velocity)
        if not mt or not t or not v:
            continue
        dx, dy = mt.x - t.x, mt.y - t.y
        dist = math.hypot(dx, dy)
        if dist <= max(3.0, mt.speed * dt):
            t.x, t.y = mt.x, mt.y
            v.dx = v.dy = 0.0
            mt.arrived = True
        else:
            v.dx = dx / dist * mt.speed
            v.dy = dy / dist * mt.speed
            mt.arrived = False


def patience_system(entities: list, dt: float, slowed=None) -> None:
    """Tick down each waiting/ordered customer's patience; at zero they give up
    (leaving). The scene reacts to the state change (reputation hit, walk them
    off). Patience keeps ticking after their order is taken — the clock is on
    the whole visit, not just standing in line. `slowed`, if given, is the one
    customer entity currently mid-haggle (weighing a proposed price); they burn
    patience at a third of the normal rate — actively negotiating shouldn't
    cost them as much as idly waiting in line. Entity has no __hash__ (plain
    dataclass), so identity is checked directly rather than via set membership."""
    for e in entities:
        c = e.get(Customer)
        if not c or c.state not in ("waiting", "ordered"):
            continue
        step = (dt / 3.0) if e is slowed else dt
        c.patience_left = max(0.0, c.patience_left - step)
        if c.patience_left <= 0.0:
            c.state = "leaving"


def cooking_system(entities: list, dt: float) -> None:
    """Advance any station that is actively cooking; prep_left reaching 0 (with a
    recipe still set) means the dish is ready to pick up."""
    for e in entities:
        st = e.get(Station)
        if st and st.recipe_id and st.prep_left > 0.0:
            st.prep_left = max(0.0, st.prep_left - dt)


def gravity_system(entities: list, dt: float) -> None:
    for e in entities:
        g, v = e.get(Gravity), e.get(Velocity)
        if not g or not v:
            continue
        v.dy = min(v.dy + config.GRAVITY * g.scale * dt, config.TERMINAL_VELOCITY)


def movement_x_system(entities: list, dt: float) -> None:
    for e in entities:
        t, v = e.get(Transform), e.get(Velocity)
        if t and v:
            t.x += v.dx * dt


def movement_y_system(entities: list, dt: float) -> None:
    for e in entities:
        t, v = e.get(Transform), e.get(Velocity)
        if t and v:
            t.y += v.dy * dt


def _movers(entities: list) -> list:
    return [e for e in entities if e.has(Transform, Collider, Velocity) and e.get(Collider).solid]


def _statics(entities: list) -> list:
    return [
        e
        for e in entities
        if e.has(Transform, Collider) and e.get(Collider).solid and Velocity not in e.components
    ]


def collision_x_system(entities: list) -> None:
    statics = _statics(entities)
    for mover in _movers(entities):
        mt, mc, mv = mover.get(Transform), mover.get(Collider), mover.get(Velocity)
        for other in statics:
            orect = _rect(other.get(Transform), other.get(Collider))
            if not _rect(mt, mc).colliderect(orect):
                continue
            if mv.dx > 0:
                mt.x = orect.left - mc.w
            elif mv.dx < 0:
                mt.x = orect.right
            mv.dx = 0.0


def collision_y_system(entities: list) -> None:
    statics = _statics(entities)
    for mover in _movers(entities):
        grounded = mover.get(Grounded)
        if grounded:
            grounded.on_ground = False
        mt, mc, mv = mover.get(Transform), mover.get(Collider), mover.get(Velocity)
        for other in statics:
            orect = _rect(other.get(Transform), other.get(Collider))
            if not _rect(mt, mc).colliderect(orect):
                continue
            if mv.dy > 0:
                mt.y = orect.top - mc.h
                if grounded:
                    grounded.on_ground = True
            elif mv.dy < 0:
                mt.y = orect.bottom
            mv.dy = 0.0
