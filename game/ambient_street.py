"""Decorative passersby for supply and service phases.

Purely visual — no colliders, no gameplay hooks. Supply lanes are world-pixel
segments derived from the SupplyScene tile layout; service lanes are screen-space
segments along the kerb/sidewalk outside the truck.
"""

from __future__ import annotations

import math
import random

import content

OFF_SCREEN_PAD = 80.0  # lane extends past the view so walkers enter/exit cleanly


def _lane_y(row: int, tile: int) -> float:
    return row * tile + tile / 2


def _lane_x(col: int, tile: int) -> float:
    return col * tile + tile / 2


def supply_lanes(
    *,
    tile: int,
    cols: int,
    rows: int,
    avenue_rows: tuple[int, ...],
    street_cols: tuple[int, ...],
    corp_front_y: float,
    local_front_y: float,
    truck_apron_y: float,
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Return walk-lane segment endpoints in world pixels."""
    left = tile
    right = (cols - 1) * tile
    top = tile
    bottom = truck_apron_y + tile
    pad = tile * 0.35

    walk: list[tuple[tuple[float, float], tuple[float, float]]] = []
    north_sidewalk = _lane_y(min(avenue_rows) - 1, tile)
    south_sidewalk = _lane_y(max(avenue_rows) + 1, tile)
    for y in (corp_front_y, north_sidewalk, south_sidewalk, local_front_y, truck_apron_y):
        walk.append((
            (left + pad - OFF_SCREEN_PAD, y),
            (right - pad + OFF_SCREEN_PAD, y),
        ))

    street_xs = {_lane_x(c, tile) for c in street_cols}
    for col in range(2, cols - 2):
        x = _lane_x(col, tile)
        if any(abs(x - sx) < tile * 0.6 for sx in street_xs):
            continue
        walk.append((
            (x, top + pad - OFF_SCREEN_PAD),
            (x, bottom - pad + OFF_SCREEN_PAD),
        ))
    return walk


def service_lanes(
    screen_h: int,
    *,
    walk_x: float,
    play_bottom: float = 540.0,
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Screen-space walk lane for the service scene: a single vertical lane down
    the left kerb, in front of the truck's service window, where the queue also
    stands. ``walk_x`` is the column the passersby stroll along; they enter above
    the screen and exit below it (or vice versa). Walkers use the same feet
    convention as customers (lane point + 22 = sprite midbottom = feet).
    """
    return [((walk_x, -OFF_SCREEN_PAD), (walk_x, play_bottom + OFF_SCREEN_PAD))]


def _path_len(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _lerp(a: tuple[float, float], b: tuple[float, float], t: float) -> tuple[float, float]:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def passer_count(base: int, location: dict) -> int:
    """Scale ambient foot traffic to match the parked spot's demand (same coupling
    as ``service_logic.build_spawn_schedule``)."""
    demand = location.get("demand_multiplier", 1.0)
    contested = 0.72 if location.get("rival_contested") else 1.0
    return max(2, round(base * demand * contested))


class StreetLife:
    """Spawns and walks decorative passersby along fixed lanes."""

    def __init__(
        self,
        walk_lanes: list,
        *,
        seed: int = 0,
        max_passers: int = 28,
        passer_speed: tuple[float, float] = (85.0, 135.0),
    ):
        self.walk_lanes = walk_lanes
        self.rng = random.Random(seed)
        self.max_passers = max_passers
        self.passer_speed = passer_speed
        self.passer_sprites = [
            content.asset_path(v["sprite"])
            for k, v in content.customers().items()
            if k != "customer_cyclist"
        ]
        self.actors: list[dict] = []
        for lane in self.walk_lanes:
            if len(self.actors) >= self.max_passers:
                break
            self._spawn(lane=lane, stagger=True)
        for lane in self.walk_lanes[:2]:
            if len(self.actors) >= self.max_passers:
                break
            self._spawn(lane=lane, stagger=True)
        while len(self.actors) < self.max_passers:
            self._spawn(stagger=True)

    def _spawn(self, *, lane=None, stagger: bool = False) -> None:
        if not self.walk_lanes:
            return
        a, b = lane if lane is not None else self.rng.choice(self.walk_lanes)
        forward = self.rng.random() < 0.5
        start, end = (a, b) if forward else (b, a)
        length = _path_len(start, end)
        if length <= 1.0:
            return
        if stagger:
            # spread the opening crowd along the approach, still off-screen / near edges
            dist = -self.rng.uniform(0.0, length * 0.55)
        else:
            dist = 0.0
        self.actors.append({
            "start": start,
            "end": end,
            "dist": dist,
            "length": length,
            "speed": self.rng.uniform(*self.passer_speed),
            "sprite": self.rng.choice(self.passer_sprites),
            "flip_x": start[0] > end[0],
        })

    def update(self, dt: float) -> None:
        alive: list[dict] = []
        for actor in self.actors:
            actor["dist"] += actor["speed"] * dt
            if actor["dist"] < actor["length"]:
                alive.append(actor)
        self.actors = alive
        need = self.max_passers - len(self.actors)
        for _ in range(min(4, need)):
            self._spawn()
        while len(self.actors) < self.max_passers:
            self._spawn()

    def positions(self):
        """Yield (feet_y, x, y, sprite_path, flip_x) for depth sorting."""
        for actor in self.actors:
            t = actor["dist"] / actor["length"]
            x, y = _lerp(actor["start"], actor["end"], t)
            yield y + 22, x, y, actor["sprite"], actor["flip_x"]
