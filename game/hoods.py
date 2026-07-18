"""Neighborhoods and free-form parking spots.

The truck is no longer limited to a handful of authored spots: it can park at any
point on the street graph. A spot's *identity* comes from the neighborhood it
falls in (rent, crowd character, blurb) and its *value* comes from the simulated
foot traffic right there — so the map is a continuous field of trade-offs rather
than five buttons.

Neighborhood assignment is nearest-centre (a Voronoi split of the map), which
needs no polygon authoring and can never leave a gap: every point on the map
belongs to exactly one district.

Pure module — no pygame, no scene state.
"""

import math

import content


def all_hoods() -> dict:
    return content.neighborhoods()


def hood_at(pos) -> str:
    """Id of the district containing a world point (nearest district centre)."""
    hs = all_hoods()
    return min(hs, key=lambda h: (hs[h]["center"][0] - pos[0]) ** 2
               + (hs[h]["center"][1] - pos[1]) ** 2)


def hood_of(pos) -> dict:
    return all_hoods()[hood_at(pos)]


def rent_at(pos) -> float:
    return hood_of(pos)["rent"]


def crowd_at(pos) -> dict:
    return hood_of(pos)["crowd"]


def move_cost(from_pos, to_pos, per_100px: float = 9.0, minimum: float = 6.0) -> float:
    """Relocating costs fuel by distance — nudges the player to commit to an area
    instead of chasing every day's hotspot across the city."""
    if from_pos is None:
        return 0.0
    d = math.dist(from_pos, to_pos)
    return round(minimum + per_100px * d / 100.0, 2)


def describe(pos) -> str:
    """'Midtown' — the label shown wherever a spot needs a human name."""
    return hood_of(pos)["name"]
