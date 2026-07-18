"""Runtime street routing over the map's nav grid — used by the graph editor.

The generator bakes a greyscale class map (nav_cost.png) beside the map image:
0 = drawn road, 80 = road shoulder, 160 = plain land, 240 = water. Loading it as
raw bytes gives fast per-pixel lookups without numpy, so the editor can re-route
an edge along real streets the moment you drop a node.

Same cost model as content/generate_traffic_map.py, so edges routed here and
edges routed by the generator come out identical.
"""
import heapq
import math
import os

import pygame

import content

# Keep these in sync with content/generate_traffic_map.py. The relaxed pass
# repairs short breaks in the raster road mask without treating water as land.
COST = (1.0, 3.0, 12.0, 400.0)   # road, shoulder, land, water
RELAXED_COST = (1.0, 3.0, 2.5, 400.0)
MAX_DETOUR = 2.2
_SQ2 = math.sqrt(2.0)
_STEPS = ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
          (1, 1, _SQ2), (1, -1, _SQ2), (-1, 1, _SQ2), (-1, -1, _SQ2))

_cache = None


class NavGrid:
    """Per-pixel cost classes for the whole map."""

    def __init__(self, cls: bytes, w: int, h: int):
        self.cls, self.w, self.h = cls, w, h

    def cost_at(self, x: int, y: int, costs=COST) -> float:
        if not (0 <= x < self.w and 0 <= y < self.h):
            return costs[3]
        return costs[self.cls[y * self.w + x]]

    def is_road(self, x: int, y: int) -> bool:
        return 0 <= x < self.w and 0 <= y < self.h and self.cls[y * self.w + x] <= 1


def load() -> NavGrid:
    """Load (and cache) nav_cost.png next to the map image."""
    global _cache
    if _cache is not None:
        return _cache
    rel = content.traffic_map()["meta"].get("map_image", "assets/images/map/nyc_map.png")
    path = os.path.join(os.path.dirname(content.asset_path(rel)), "nav_cost.png")
    surf = pygame.image.load(path)
    w, h = surf.get_size()
    raw = pygame.image.tostring(surf, "RGB")
    # every 3rd byte is the class, quantized back to 0..3
    cls = bytes(min(3, raw[i * 3] // 80) for i in range(w * h))
    _cache = NavGrid(cls, w, h)
    return _cache


def snap_to_road(grid: NavGrid, pos, radius: int = 26):
    """Nearest drawn-road pixel to a world point (unchanged if none in range)."""
    x, y = int(pos[0]), int(pos[1])
    if grid.is_road(x, y):
        return (x, y)
    best, bp = None, (x, y)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            d = dx * dx + dy * dy
            if d > radius * radius or (best is not None and d >= best):
                continue
            if grid.is_road(x + dx, y + dy):
                best, bp = d, (x + dx, y + dy)
    return bp


def _route_path(grid: NavGrid, start, goal, margin: int, costs):
    x0 = max(0, min(start[0], goal[0]) - margin)
    y0 = max(0, min(start[1], goal[1]) - margin)
    x1 = min(grid.w - 1, max(start[0], goal[0]) + margin)
    y1 = min(grid.h - 1, max(start[1], goal[1]) + margin)

    def h(x, y):
        dx, dy = abs(x - goal[0]), abs(y - goal[1])
        return max(dx, dy) + (_SQ2 - 1) * min(dx, dy)

    dist = {start: 0.0}
    prev = {}
    pq = [(h(*start), start)]
    seen = set()
    while pq:
        f, cur = heapq.heappop(pq)
        if cur == goal:
            break
        if cur in seen:
            continue
        seen.add(cur)
        d = dist[cur]
        cx, cy = cur
        for dx, dy, step in _STEPS:
            nx, ny = cx + dx, cy + dy
            if not (x0 <= nx <= x1 and y0 <= ny <= y1):
                continue
            nd = d + step * grid.cost_at(nx, ny, costs)
            if nd < dist.get((nx, ny), 1e18):
                dist[(nx, ny)] = nd
                prev[(nx, ny)] = cur
                heapq.heappush(pq, (nd + h(nx, ny), (nx, ny)))
    if goal not in dist:
        return None

    path, cur = [goal], goal
    while cur != start:
        cur = prev[cur]
        path.append(cur)
    path.reverse()
    return path


def _detour_ratio(path, start, goal):
    direct = math.dist(start, goal)
    if direct <= 1e-6:
        return 1.0
    return sum(math.dist(p, q) for p, q in zip(path, path[1:])) / direct


def route(grid: NavGrid, a, b, margin: int = 90, simplify: float = 1.1):
    """Street-following waypoints from a to b, or None if unreachable.

    Returns the same `via` list shape the generator writes into traffic_map.json.
    """
    start = (int(a[0]), int(a[1]))
    goal = (int(b[0]), int(b[1]))
    path = _route_path(grid, start, goal, margin, COST)
    if path is None:
        return None
    if _detour_ratio(path, start, goal) > MAX_DETOUR:
        fallback = _route_path(grid, start, goal, margin, RELAXED_COST)
        if fallback is not None and _detour_ratio(fallback, start, goal) < \
                _detour_ratio(path, start, goal):
            path = fallback

    pts = _rdp(path, simplify)[1:-1]
    return [[p[0], p[1]] for p in pts
            if abs(p[0] - start[0]) + abs(p[1] - start[1]) > 4
            and abs(p[0] - goal[0]) + abs(p[1] - goal[1]) > 4][:48]


def _rdp(points, eps):
    """Ramer-Douglas-Peucker polyline simplification (iterative)."""
    if len(points) < 3:
        return list(points)
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        i0, i1 = stack.pop()
        ax, ay = points[i0]
        bx, by = points[i1]
        dx, dy = bx - ax, by - ay
        norm = math.hypot(dx, dy) or 1.0
        dmax, imax = -1.0, None
        for i in range(i0 + 1, i1):
            px, py = points[i]
            d = abs(dy * (px - ax) - dx * (py - ay)) / norm
            if d > dmax:
                dmax, imax = d, i
        if dmax > eps and imax is not None:
            keep[imax] = True
            stack.append((i0, imax))
            stack.append((imax, i1))
    return [p for p, k in zip(points, keep) if k]
