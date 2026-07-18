"""A scrollable top-down tile map + a follow camera for the supply market.

World space is plain pixels — the same space Transform/Collider live in — so the
engine's movement/collision systems are unchanged; only rendering learns about
the camera. The Camera maps a world point to the screen with a pure translation
that keeps a target centred but clamps to the world edges, and ``draw_tilemap``
blits only the tiles inside the current view.

Kept out of ``engine/`` for the same reason ``map_view.py`` is: it's game-view
glue, not core simulation. The camera math is pure and testable without a display
(see ``tests/test_tilemap.py``); ``draw_tilemap`` is the only part that touches a
Surface.
"""

from dataclasses import dataclass

import pygame


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


@dataclass
class TileMap:
    """A row-major grid of tile keys drawn at ``tile_size`` px each.

    ``tiles[row][col]`` is the asset key for that cell (or ``None`` to skip it).
    World size is derived from the grid so a Camera can clamp to it.
    """

    tiles: list[list[str | None]]
    tile_size: int = 64

    @property
    def rows(self) -> int:
        return len(self.tiles)

    @property
    def cols(self) -> int:
        return len(self.tiles[0]) if self.tiles else 0

    @property
    def world_w(self) -> int:
        return self.cols * self.tile_size

    @property
    def world_h(self) -> int:
        return self.rows * self.tile_size


class Camera:
    """A follow camera: ``(x, y)`` is the world point drawn at the view's top-left.

    ``center_on`` keeps a target centred but clamps so the view never runs off the
    world; an axis whose world extent is smaller than the view is centred instead.
    """

    def __init__(self, view_w: int, view_h: int, world_w: int, world_h: int):
        self.view_w = view_w
        self.view_h = view_h
        self.world_w = world_w
        self.world_h = world_h
        self.x = 0.0
        self.y = 0.0
        self._clamp()

    def center_on(self, cx: float, cy: float) -> None:
        self.x = cx - self.view_w / 2
        self.y = cy - self.view_h / 2
        self._clamp()

    def _clamp(self) -> None:
        self.x = self._axis(self.x, self.world_w, self.view_w)
        self.y = self._axis(self.y, self.world_h, self.view_h)

    @staticmethod
    def _axis(v: float, world: int, view: int) -> float:
        if world <= view:
            return (world - view) / 2.0  # centre a world smaller than the view
        return _clamp(v, 0.0, world - view)

    def world_to_screen(self, wx: float, wy: float) -> tuple[float, float]:
        return (wx - self.x, wy - self.y)

    def screen_to_world(self, sx: float, sy: float) -> tuple[float, float]:
        return (sx + self.x, sy + self.y)

    def visible_tile_range(self, tile_size: int) -> tuple[int, int, int, int]:
        """Half-open ``(col0, row0, col1, row1)`` of tiles touching the view.

        Clamped at the low end to 0; the high end is *not* clamped to the grid so
        callers stay decoupled from map dimensions (``draw_tilemap`` clamps it).
        """
        col0 = max(0, int(self.x // tile_size))
        row0 = max(0, int(self.y // tile_size))
        col1 = int((self.x + self.view_w) // tile_size) + 1
        row1 = int((self.y + self.view_h) // tile_size) + 1
        return col0, row0, col1, row1


def draw_tilemap(surface: pygame.Surface, tilemap: TileMap, camera: Camera, image_for) -> None:
    """Blit only the tiles inside the camera view. ``image_for(key)`` -> Surface."""
    ts = tilemap.tile_size
    col0, row0, col1, row1 = camera.visible_tile_range(ts)
    col1 = min(col1, tilemap.cols)
    row1 = min(row1, tilemap.rows)
    for row in range(row0, row1):
        for col in range(col0, col1):
            key = tilemap.tiles[row][col]
            if key is None:
                continue
            sx, sy = camera.world_to_screen(col * ts, row * ts)
            surface.blit(image_for(key), (int(sx), int(sy)))
