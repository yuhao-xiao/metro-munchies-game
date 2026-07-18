"""Shared traffic-visualization widgets used by the map overlay and the report.

Scenes own their layout rects and input; this module owns drawable state and the
drawing itself:

  - `TrafficData`   — an adapter wrapping (graph, history): precomputes the one
                      global intensity normalization and answers per-(day,bucket)
                      queries. Tests can hand in a stand-in with the same shape.
  - `draw_city_base`— the NYC map (land, East River, Brooklyn, Central Park,
                      streets, bridges, subway markers), drawn from primitives at
                      any transform, shared by both scenes.
  - `Scrubber`      — timeline playback state (play/pause/drag/seek).
  - `DotField`      — ambient pedestrian dots, spawned density-proportional to
                      flow, capped and walked along street polylines.
  - `TrafficView`   — ties a Scrubber + DotField + the heat layer together.

Pure geometry (`polyline_cumlens`, `point_along`) lives at module level for
headless tests. All motion happens in `update(dt)` on the fixed tick; `draw`
never mutates state.
"""

import math
import random

import pygame

import content
import traffic
import ui
from engine import config

NUM_BUCKETS = traffic.NUM_BUCKETS

# ---- ambient dots ----
MAX_DOTS = 170
DOT_SPEED = (34.0, 60.0)   # world px/sec; fixed per dot at spawn (not playback-scaled)
DOT_FADE_S = 0.4
DOT_SIZE = 2
# ---- playback ----
PLAY_SPEED = 4.4           # buckets/sec -> a 96-bucket day loops in ~22s
# ---- heat layer ----
HEAT_ALPHA = 190
HEAT_W_MIN, HEAT_W_MAX = 2, 8
HEAT_MIN_FRAC = 0.02


# --------------------------------------------------------------------------- #
# pure polyline geometry
# --------------------------------------------------------------------------- #
def polyline_cumlens(poly) -> list:
    cl = [0.0]
    for i in range(1, len(poly)):
        cl.append(cl[-1] + math.dist(poly[i - 1], poly[i]))
    return cl


def point_along(poly, cumlens, dist):
    """Point at `dist` along the polyline; clamps to the endpoints."""
    total = cumlens[-1] if cumlens else 0.0
    if total <= 0:
        return poly[0]
    dist = max(0.0, min(total, dist))
    for i in range(1, len(cumlens)):
        if dist <= cumlens[i]:
            seg = cumlens[i] - cumlens[i - 1] or 1.0
            t = (dist - cumlens[i - 1]) / seg
            ax, ay = poly[i - 1]
            bx, by = poly[i]
            return (ax + (bx - ax) * t, ay + (by - ay) * t)
    return poly[-1]


# --------------------------------------------------------------------------- #
# the street network, shared by every map scene
# --------------------------------------------------------------------------- #
STREET_COLOR = (206, 60, 50)   # bold: the network is the subject
STREET_DIM = (112, 36, 32)     # recessive: heat is the subject, streets are context
STREET_EDGE = (58, 16, 14)
STREET_W_MIN, STREET_W_MAX = 2, 7


def street_width(scale: float) -> int:
    return max(STREET_W_MIN, min(STREET_W_MAX, int(round(1.6 + scale * 2.4))))


def draw_street_graph(surface, graph, transform, color=STREET_COLOR, casing=True):
    """Draw the walkable street network — the same edges the sim walks and the
    graph editor edits. Every map shows it so the player can see exactly where
    the truck may park; the heat overlay then lights these lines up by flow.
    """
    s, ox, oy = transform
    w = street_width(s)
    lines = []
    for line in graph.polylines:
        pts = [(int(x * s + ox), int(y * s + oy)) for x, y in line]
        if len(pts) >= 2:
            lines.append(pts)
    if casing:  # dark casing keeps the red legible over bright map colours
        for pts in lines:
            pygame.draw.lines(surface, STREET_EDGE, False, pts, w + 2)
    for pts in lines:
        pygame.draw.lines(surface, color, False, pts, w)


# --------------------------------------------------------------------------- #
# the animated location pin, shared by every map scene for a consistent look
# --------------------------------------------------------------------------- #
def pin_phases(ids) -> dict:
    """Stagger pulse phases per location so pins don't blink in unison."""
    return {lid: i * 1.25 for i, lid in enumerate(ids)}


def draw_spot_pin(surface, assets, name, pos, t, phase=0.0, *, selected=False,
                  parked=False, contested=False, scale=1.0, label=True,
                  truck_image=None):
    """One pulsing location marker: halo ring, shadowed glossy disc, name tag."""
    hot = selected or parked
    color = ui.ACCENT if selected else (ui.GOOD if parked else ui.WHITE)
    pulse = (math.sin(t * 2.4 + phase) + 1.0) / 2.0
    sx = int(pos[0])
    sy = int(pos[1]) - (int(round(2.5 * scale * pulse)) if hot else 0)  # gentle bob

    # expanding halo so the spot reads as a live marker, not a dot
    halo_r = int(((14 if hot else 11) + (8 if hot else 5) * pulse) * scale)
    alpha = int((95 if hot else 60) * (1.0 - 0.7 * pulse))
    if alpha > 4:
        d = halo_r * 2 + 6
        halo = pygame.Surface((d, d), pygame.SRCALPHA)
        pygame.draw.circle(halo, (*color, alpha), (d // 2, d // 2), halo_r,
                           max(2, int(3 * scale)))
        surface.blit(halo, (sx - d // 2, sy - d // 2))

    sw, sh = int(24 * scale), int(10 * scale)
    shadow = pygame.Surface((sw, sh), pygame.SRCALPHA)
    pygame.draw.ellipse(shadow, (0, 0, 0, 100), (0, 0, sw, sh))
    surface.blit(shadow, (sx - sw // 2, sy + int(7 * scale)))

    r = int((11 if hot else 9) * scale)
    pygame.draw.circle(surface, (16, 14, 20), (sx, sy), r + 2)
    pygame.draw.circle(surface, color, (sx, sy), r)
    pygame.draw.circle(surface, (16, 14, 20), (sx, sy), r, 2)
    pygame.draw.circle(surface, (255, 252, 245), (sx - max(1, int(2 * scale)),
                                                  sy - max(2, int(3 * scale))),
                       max(2, int(3 * scale)))  # gloss

    if contested:
        cx, cy = sx + r - 2, sy - r + 2
        pygame.draw.circle(surface, ui.BAD, (cx, cy), max(3, int(5 * scale)))
        pygame.draw.circle(surface, (16, 14, 20), (cx, cy), max(3, int(5 * scale)), 1)
    if parked:
        if truck_image is None:
            ti = assets.image(content.asset_path("assets/images/ui/truck_icon.png"))
            tsz = int(22 * scale)
            truck_image = pygame.transform.smoothscale(ti, (tsz, tsz))
        surface.blit(truck_image,
                     truck_image.get_rect(midbottom=(sx, sy - r - 2)))

    if label:
        size = 13 if hot else 12
        w, h = assets.font(size).render(name, True, ui.WHITE).get_size()
        box = pygame.Rect(sx - w // 2 - 6, sy + r + 5, w + 12, h + 6)
        ui.panel(surface, box, (14, 16, 22), border=ui.ACCENT if selected else None)
        ui.text(surface, assets, name, box.center, size=size, color=color, center=True)


def draw_event_markers(surface, assets, events, transform, day: int,
                       minute_of_day: int, t: float = 0.0) -> None:
    """Draw active timed-event areas at the map's displayed clock.

    Event geometry is world-space, so the translucent area, pulse, and label all
    pan and zoom with the same transform as streets, heat, dots, and the truck.
    """
    s, ox, oy = transform
    active = [e for e in events if traffic.event_active(e, day, minute_of_day)]
    for i, event in enumerate(active):
        wx, wy = event.get("pos", (0, 0))
        x, y = int(wx * s + ox), int(wy * s + oy)
        radius = max(12, int(float(event.get("radius", 90)) * s))
        warn = event.get("marker") == "warn"
        color = ui.BAD if warn else ui.GOOD
        pulse = (math.sin(t * 3.0 + i * 1.7) + 1.0) / 2.0

        diameter = radius * 2 + 8
        area = pygame.Surface((diameter, diameter), pygame.SRCALPHA)
        center = (diameter // 2, diameter // 2)
        pygame.draw.circle(area, (*color, 28 if warn else 34), center, radius)
        pygame.draw.circle(area, (*color, int(125 + 70 * pulse)), center,
                           max(2, radius - int(3 * pulse)), max(2, int(3 * s)))
        surface.blit(area, (x - diameter // 2, y - diameter // 2))

        pin_r = max(5, int(7 * min(1.8, max(0.8, s))))
        pygame.draw.circle(surface, (16, 14, 20), (x, y), pin_r + 2)
        pygame.draw.circle(surface, color, (x, y), pin_r)
        mark = "!" if warn else "+"
        ui.text(surface, assets, mark, (x, y - 1), size=11, color=ui.WHITE, center=True)

        label = event.get("label", "Traffic event")
        timing = traffic.event_time_label(event)
        w = max(assets.font(11).size(label)[0], assets.font(10).size(timing)[0]) + 12
        box = pygame.Rect(x - w // 2, y + pin_r + 5, w, 34)
        ui.panel(surface, box, (14, 16, 22), border=color)
        ui.text(surface, assets, label, (box.centerx, box.y + 4),
                size=11, color=color, center=True)
        ui.text(surface, assets, timing, (box.centerx, box.y + 18),
                size=10, color=ui.WHITE, center=True)


# --------------------------------------------------------------------------- #
# data adapter
# --------------------------------------------------------------------------- #
class TrafficData:
    """Read model over one run's traffic history, with fixed normalization."""

    def __init__(self, graph, history: dict):
        self.graph = graph
        self.history = history
        self.days = sorted(history)
        n_edges = len(graph.edges)
        # global norm: 95th percentile of per-edge per-bucket total flow, so the
        # heat scale is fixed across days/buckets (honest scrubbing & comparison).
        vals = [f[0] + f[1] for dt in history.values() for b in dt.flows for f in b
                if f[0] + f[1] > 0]
        vals.sort()
        self.norm = (vals[int(len(vals) * 0.95)] if vals else 1.0) or 1.0
        self.peak_total = max(
            (sum(f[0] + f[1] for f in b) for dt in history.values() for b in dt.flows),
            default=1.0) or 1.0
        self._n_edges = n_edges

    def day_traffic(self, day):
        return self.history.get(day)

    def edge_intensity(self, day, bucket_f) -> list:
        """Per-edge intensity 0..1, linearly interpolated between buckets."""
        dt = self.history.get(day)
        if not dt:
            return [0.0] * self._n_edges
        b0 = max(0, min(NUM_BUCKETS - 1, int(bucket_f)))
        b1 = min(NUM_BUCKETS - 1, b0 + 1)
        t = bucket_f - int(bucket_f)
        f0, f1 = dt.flows[b0], dt.flows[b1]
        out = []
        for ei in range(self._n_edges):
            v = (f0[ei][0] + f0[ei][1]) * (1 - t) + (f1[ei][0] + f1[ei][1]) * t
            out.append(min(1.0, v / self.norm))
        return out

    def total_at(self, day, bucket) -> float:
        dt = self.history.get(day)
        if not dt:
            return 0.0
        b = max(0, min(NUM_BUCKETS - 1, int(bucket)))
        return sum(f[0] + f[1] for f in dt.flows[b])

    def sample(self, day, bucket, k, rng) -> list:
        dt = self.history.get(day)
        if not dt or k <= 0:
            return []
        return traffic.sample_edges(self.graph, dt, bucket, k, rng)


def data_from_run(run):
    """Build a TrafficData from a RunState's simulated history."""
    return TrafficData(traffic.load_graph(), run.traffic_history)


# --------------------------------------------------------------------------- #
# scrubber
# --------------------------------------------------------------------------- #
class Scrubber:
    def __init__(self, n_buckets: int, playing: bool = True, speed: float = PLAY_SPEED,
                 max_f: float | None = None):
        self.n = n_buckets
        self.bucket_f = 0.0
        self.playing = playing
        self.dragging = False
        self.speed = speed
        self.max_f = max_f  # latest reachable bucket (live "now" cap); None = free

    def _clamp(self, f: float) -> float:
        hi = self.n - 1 if self.max_f is None else min(self.n - 1, self.max_f)
        return max(0.0, min(hi, f))

    def step(self, dt: float) -> None:
        if self.playing and not self.dragging:
            nf = self.bucket_f + self.speed * dt
            if self.max_f is not None and nf >= self.max_f:
                self.bucket_f = self.max_f   # replay caught up to "now": hold
                self.playing = False
            else:
                self.bucket_f = nf % self.n

    def seek_frac(self, frac: float) -> None:
        frac = max(0.0, min(1.0, frac))
        self.bucket_f = self._clamp(frac * (self.n - 1))

    def nudge(self, k: int) -> None:
        self.playing = False
        self.bucket_f = self._clamp(int(round(self.bucket_f)) + k)

    def toggle(self) -> None:
        self.playing = not self.playing

    @property
    def bucket(self) -> int:
        return min(self.n - 1, int(self.bucket_f))

    @property
    def frac(self) -> float:
        return self.bucket_f / (self.n - 1) if self.n > 1 else 0.0


# --------------------------------------------------------------------------- #
# ambient dots
# --------------------------------------------------------------------------- #
class DotField:
    def __init__(self, data: TrafficData, seed: int = 0, max_dots: int = MAX_DOTS):
        self.data = data
        self.graph = data.graph
        self.rng = random.Random(seed)
        self.max_dots = max_dots
        self.cumlens = [polyline_cumlens(p) for p in self.graph.polylines]
        self.dots: list = []
        self.day = None

    def set_day(self, day) -> None:
        self.day = day
        self.dots = []

    def _target(self, day, bucket) -> int:
        if self.data.peak_total <= 0:
            return 0
        return int(round(self.max_dots * self.data.total_at(day, bucket)
                         / self.data.peak_total))

    def snapshot(self, day, bucket) -> None:
        """Instantly repopulate for (day, bucket) — a frozen still of that moment.

        Used when time is jumped (day switch, scrubbing while paused) instead of
        letting dots walk: paused time means paused pedestrians.
        """
        self.day = day
        self.dots = []
        b = int(bucket)
        for ei, fwd in self.data.sample(day, b, self._target(day, b), self.rng):
            total = self.cumlens[ei][-1]
            self.dots.append({
                "ei": ei, "fwd": fwd, "pos": self.rng.uniform(0, total),
                "speed": self.rng.uniform(*DOT_SPEED), "fade": 1.0, "fading": False,
            })

    def update(self, dt: float, day, bucket_f: float) -> None:
        self.day = day
        alive = []
        for d in self.dots:
            d["pos"] += d["speed"] * dt
            if d["fading"]:
                d["fade"] -= dt / DOT_FADE_S
                if d["fade"] <= 0:
                    continue
            if d["pos"] >= self.cumlens[d["ei"]][-1]:
                continue  # walked off the far end
            alive.append(d)
        self.dots = alive

        bucket = int(bucket_f)
        target = self._target(day, bucket)
        active = [d for d in self.dots if not d["fading"]]
        if len(active) < target:
            need = min(3, target - len(active))
            for ei, fwd in self.data.sample(day, bucket, need, self.rng):
                total = self.cumlens[ei][-1]
                self.dots.append({
                    "ei": ei, "fwd": fwd, "pos": self.rng.uniform(0, total),
                    "speed": self.rng.uniform(*DOT_SPEED), "fade": 1.0, "fading": False,
                })
        elif len(active) > target:
            for d in active[target:]:
                d["fading"] = True

    def positions(self):
        """Yield (map_x, map_y, alpha_frac) for each live dot."""
        for d in self.dots:
            cl = self.cumlens[d["ei"]]
            dist = d["pos"] if d["fwd"] else (cl[-1] - d["pos"])
            x, y = point_along(self.graph.polylines[d["ei"]], cl, dist)
            yield x, y, max(0.0, min(1.0, d["fade"]))


# --------------------------------------------------------------------------- #
# combined heat + dots view
# --------------------------------------------------------------------------- #
class TrafficView:
    """Heat + ambient dots for one day, drawn through a live (scale, ox, oy)
    transform so it pans/zooms with the camera each frame.

    Dots move only while playback time moves: paused/dragged time freezes them,
    and jumping the clock (scrub, day switch) swaps in a still of that moment.
    """

    def __init__(self, data: TrafficData, day, seed: int = 0, max_dots: int = MAX_DOTS,
                 max_bucket: int | None = None):
        self.data = data
        self.graph = data.graph
        self.day = day
        self.scrubber = Scrubber(NUM_BUCKETS,
                                 max_f=None if max_bucket is None else float(max_bucket))
        self.dots = DotField(data, seed, max_dots)
        self.dots.snapshot(day, self.scrubber.bucket)
        self._dot_bucket = self.scrubber.bucket
        self._layer = pygame.Surface((config.SCREEN_W, config.SCREEN_H), pygame.SRCALPHA)

    def set_day(self, day) -> None:
        self.day = day
        self.dots.snapshot(day, self.scrubber.bucket)
        self._dot_bucket = self.scrubber.bucket

    def update(self, dt: float) -> None:
        moving = self.scrubber.playing and not self.scrubber.dragging
        self.scrubber.step(dt)
        b = self.scrubber.bucket
        if moving:
            self.dots.update(dt, self.day, self.scrubber.bucket_f)
            self._dot_bucket = b
        elif b != self._dot_bucket:   # clock jumped while frozen: show that moment
            self.dots.snapshot(self.day, b)
            self._dot_bucket = b

    def follow(self, day, bucket_f: float, dt: float) -> None:
        """Advance dots while an external gameplay clock drives the heatmap."""
        if day != self.day:
            self.day = day
            self.dots.snapshot(day, bucket_f)
        self.scrubber.playing = False
        self.scrubber.max_f = bucket_f
        self.scrubber.bucket_f = self.scrubber._clamp(bucket_f)
        self.dots.update(dt, day, bucket_f)
        self._dot_bucket = int(bucket_f)

    def draw(self, surface, transform) -> None:
        s, ox, oy = transform
        layer = self._layer
        layer.fill((0, 0, 0, 0))
        inten = self.data.edge_intensity(self.day, self.scrubber.bucket_f)
        for ei, line in enumerate(self.graph.polylines):
            fr = inten[ei]
            if fr <= HEAT_MIN_FRAC:
                continue
            col = ui.heat_color(fr)
            w = max(2, int((HEAT_W_MIN + (HEAT_W_MAX - HEAT_W_MIN) * fr) * min(2.0, s * 1.4)))
            pts = [(int(px * s + ox), int(py * s + oy)) for px, py in line]
            if len(pts) >= 2:
                pygame.draw.lines(layer, (*col, HEAT_ALPHA), False, pts, w)
        dsz = max(2, int(DOT_SIZE * min(3.0, s * 2)))
        for mx, my, a in self.dots.positions():
            x, y = int(mx * s + ox), int(my * s + oy)
            layer.fill((*ui.WHITE, int(220 * a)), (x, y, dsz, dsz))
        surface.blit(layer, (0, 0))
