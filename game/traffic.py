"""Pure NYC pedestrian-traffic simulation — the substrate under location demand.

No pygame, no scene state (mirrors service_logic.py's contract). Deterministic
given a seed, so a run's traffic history is reproducible, headless-testable, and
un-save-scummable. Runs as a per-day batch at day-advance.

The model is agent-based in *behaviour* but executed by **cohort** for speed: a
cohort is every pedestrian sharing an (origin, destination, departure bucket,
route variant), carried as one float count walked down a precomputed path. Three
flow layers all reuse one cached route table:

  1. inbound   — subway/bus/gate arrivals fan out to attraction zones,
  2. lunch      — office zones send a midday out-and-back to food/park zones,
  3. outbound   — zones return cohorts to transit throughout the day,
  4. local      — meal, recreation and nightlife trips move zone-to-zone.

Route choice is NOT pure shortest path (that funnels everyone onto one street):
each origin has K=3 cached Dijkstra variants over jittered edge weights, and
cohorts split across them, so flow spreads over parallel streets. Routes are
seeded by the run (not the day), so which streets are "main" stays stable across
days — that is what makes reading the traffic trend a learnable skill.

The visualization layer (traffic_view.py) consumes load_graph(), the DayTraffic
records in RunState.traffic_history, location_trend(), sample_edges() and
bucket_label(); it owns all normalization and drawing.
"""

import heapq
import math
import random
from dataclasses import dataclass

import content
import hoods
from state import DayTraffic

# ---- time grid ----
NUM_BUCKETS = 96
BUCKET_MIN = 15
DAY_START_HOUR = 0
# Kept as report annotations; gameplay demand uses the selected work window.
LUNCH_START, LUNCH_END = 44, 57  # 11:00 .. 14:15
MAX_WORK_MIN = 10 * 60
REAL_SECONDS_AT_MAX_SHIFT = 180.0

# ---- routing ----
K_VARIANTS = 3
VARIANT_SPLIT = (0.55, 0.30, 0.15)
JITTER_LO, JITTER_HI = 0.85, 1.30

# ---- history retention ----
KEEP_DAYS = 10

# ---- demand coupling ----
DEMAND_LO, DEMAND_HI = 0.80, 1.40
CONTESTED_RATIO = 1.45  # prime curbs draw rival trucks that split the queue
SPOT_RADIUS = 70.0      # how far a spot "reaches" for passing foot traffic

_INF = float("inf")


@dataclass(frozen=True)
class TrafficGraph:
    node_ids: list          # stable order (JSON insertion order)
    node_index: dict        # id -> idx
    nodes: dict             # id -> raw JSON record
    pos: list               # idx -> (x, y)
    kinds: list             # idx -> kind string
    edges: list             # idx -> (ai, bi) with ai < bi
    lengths: list           # idx -> polyline pixel length
    minutes: list           # idx -> walk minutes (length / walk_px_per_min)
    polylines: list         # idx -> [(x, y), ...] street-following geometry
    cumlens: list           # idx -> cumulative lengths along the polyline
    adj: list               # node idx -> [(neighbor idx, edge idx)]
    sources: list           # subway + bus + gate node indices
    zones: list             # zone node indices
    hood_edges: dict        # neighborhood id -> [edge idx] (edges in that district)


_graph: TrafficGraph | None = None
_routes: dict = {}
_shift_ref_cache: dict = {}
_bucket_ref_cache: dict = {}
_node_weights_cache: dict = {}


def reset_caches() -> None:
    """Drop cached graph/routes — for tests that swap out content."""
    global _graph
    _graph = None
    _routes.clear()
    _shift_ref_cache.clear()
    _bucket_ref_cache.clear()
    _node_weights_cache.clear()


def real_shift_seconds(duration_min: int) -> float:
    """Wall-clock duration for a selected shift (10 game hours == 3 minutes)."""
    duration = max(60, min(MAX_WORK_MIN, int(duration_min)))
    return REAL_SECONDS_AT_MAX_SHIFT * duration / MAX_WORK_MIN


def shift_clock(day: int, start_min: int, duration_min: int, elapsed_s: float):
    """Return (campaign day, minute-of-day) at a point in a compressed shift."""
    real_len = real_shift_seconds(duration_min)
    frac = max(0.0, min(1.0, elapsed_s / real_len if real_len else 1.0))
    absolute = (day - 1) * 1440 + int(start_min) + frac * int(duration_min)
    absolute = int(absolute)
    return absolute // 1440 + 1, absolute % 1440


def shift_bucket_refs(day: int, start_min: int, duration_min: int) -> list[tuple[int, int]]:
    """Chronological (day, bucket) pairs touched by a 15-minute-aligned shift."""
    start = (day - 1) * 1440 + int(start_min)
    count = max(1, math.ceil(int(duration_min) / BUCKET_MIN))
    refs = []
    for i in range(count):
        absolute = start + i * BUCKET_MIN
        refs.append((absolute // 1440 + 1, (absolute % 1440) // BUCKET_MIN))
    return refs


def format_clock(minute_of_day: int) -> str:
    minute = int(minute_of_day) % 1440
    h, m = divmod(minute, 60)
    suffix = "AM" if h < 12 else "PM"
    shown = h % 12 or 12
    return f"{shown}:{m:02d} {suffix}"


def shift_label(day: int, start_min: int, duration_min: int) -> str:
    end_abs = (day - 1) * 1440 + start_min + duration_min
    end_day, end_min = end_abs // 1440 + 1, end_abs % 1440
    return (f"{weekday_label(day)} {format_clock(start_min)} - "
            f"{weekday_label(end_day)} {format_clock(end_min)}")


# --------------------------------------------------------------------------- #
# Street geometry: snapping a free-form parking spot onto the network
# --------------------------------------------------------------------------- #
def _point_on(line, cum, dist):
    """Point at `dist` along a polyline."""
    dist = max(0.0, min(cum[-1], dist))
    for i in range(1, len(cum)):
        if dist <= cum[i]:
            seg = cum[i] - cum[i - 1] or 1.0
            t = (dist - cum[i - 1]) / seg
            ax, ay = line[i - 1]
            bx, by = line[i]
            return (ax + (bx - ax) * t, ay + (by - ay) * t)
    return line[-1]


def _dist_to_edge(line, pos):
    """(distance, closest_point) from a world point to a polyline."""
    px, py = pos
    best = (_INF, line[0])
    for i in range(len(line) - 1):
        ax, ay = line[i]
        bx, by = line[i + 1]
        dx, dy = bx - ax, by - ay
        den = dx * dx + dy * dy
        t = 0.0 if den == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / den))
        cx, cy = ax + dx * t, ay + dy * t
        d = math.hypot(px - cx, py - cy)
        if d < best[0]:
            best = (d, (cx, cy))
    return best


def snap_to_street(graph: TrafficGraph, pos):
    """Nearest point on the street network -> (world_pos, edge_idx, distance).

    This is what makes free-form parking feel solid: the player drags anywhere
    and the truck sticks to the curb of the closest street.
    """
    best = (_INF, None, None)
    for ei, line in enumerate(graph.polylines):
        d, p = _dist_to_edge(line, pos)
        if d < best[0]:
            best = (d, p, ei)
    return best[1], best[2], best[0]


def foot_at(day_traffic: DayTraffic, graph: TrafficGraph, pos, radius: float = 70.0) -> dict:
    """Foot traffic passing near a world point: {'total','window','by_bucket'}.

    Each street within `radius` contributes its flow, weighted down with
    distance — so a spot's worth is the crowd that actually walks past it.
    """
    weights = _spot_edge_weights(graph, pos, radius)
    by_bucket = [
        round(sum((day_traffic.flows[b][ei][0] + day_traffic.flows[b][ei][1]) * w
                  for ei, w in weights), 2)
        for b in range(NUM_BUCKETS)
    ]
    return {"total": round(sum(by_bucket), 2),
            "window": round(sum(by_bucket[LUNCH_START:LUNCH_END]), 2),
            "by_bucket": by_bucket}


def _spot_edge_weights(graph: TrafficGraph, pos, radius: float = SPOT_RADIUS) -> list:
    """Nearby edge weights for one position; geometry is evaluated only once.
    No spot picked yet (pos is None) means no nearby edges — same neutral
    default `spot_location` uses before the player parks anywhere."""
    if pos is None:
        return []
    weights = []
    for ei, line in enumerate(graph.polylines):
        d, _ = _dist_to_edge(line, pos)
        if d < radius:
            weights.append((ei, 1.0 - d / radius))
    return weights


def _weighted_bucket(day_traffic: DayTraffic, weights: list, bucket: int) -> float:
    return round(sum(
        (day_traffic.flows[bucket][ei][0] + day_traffic.flows[bucket][ei][1]) * w
        for ei, w in weights
    ), 2)


def _node_edge_weights(graph: TrafficGraph) -> list[list]:
    key = id(graph)
    if key not in _node_weights_cache:
        _node_weights_cache[key] = [_spot_edge_weights(graph, p) for p in graph.pos]
    return _node_weights_cache[key]


def foot_for_shift(history: dict, graph: TrafficGraph, pos, day: int,
                   start_min: int, duration_min: int) -> dict:
    """Passing flow at a spot over an exact selected window, including midnight."""
    weights = _spot_edge_weights(graph, pos)
    values = []
    for d, b in shift_bucket_refs(day, start_min, duration_min):
        dt = history.get(d)
        values.append(_weighted_bucket(dt, weights, b) if dt else 0.0)
    return {"total": round(sum(values), 2), "by_bucket": values}


def shift_flow_profile(history: dict, graph: TrafficGraph, pos, day: int,
                       start_min: int, duration_min: int) -> list[dict]:
    """Quarter-hour passing-flow ratios used to schedule service walk-ups."""
    weights = _spot_edge_weights(graph, pos)
    out = []
    for i, (d, b) in enumerate(shift_bucket_refs(day, start_min, duration_min)):
        dt = history.get(d)
        if not dt:
            out.append({"offset_min": i * BUCKET_MIN, "flow": 0.0, "ratio": 0.0})
            continue
        flow = _weighted_bucket(dt, weights, b)
        ref = _bucket_reference(dt, graph, b)
        out.append({"offset_min": i * BUCKET_MIN, "flow": flow, "ratio": flow / ref})
    return out


def hood_foot(day_traffic, graph: TrafficGraph) -> dict:
    """Per-district totals, used by the end-of-day trends."""
    out = {}
    for h, eids in graph.hood_edges.items():
        by_bucket = [round(sum(day_traffic.flows[b][ei][0] + day_traffic.flows[b][ei][1]
                               for ei in eids), 2) for b in range(NUM_BUCKETS)]
        out[h] = {"total": round(sum(by_bucket), 2),
                  "window": round(sum(by_bucket[LUNCH_START:LUNCH_END]), 2),
                  "by_bucket": by_bucket}
    return out


def spot_reference_shift(history: dict, graph: TrafficGraph, day: int,
                         start_min: int, duration_min: int) -> float:
    refs = shift_bucket_refs(day, start_min, duration_min)
    key = (id(graph), tuple((id(history.get(d)), b) for d, b in refs))
    if key in _shift_ref_cache:
        return _shift_ref_cache[key]
    vals = []
    for weights in _node_edge_weights(graph):
        total = 0.0
        for d, b in refs:
            dt = history.get(d)
            total += _weighted_bucket(dt, weights, b) if dt else 0.0
        vals.append(total)
    vals.sort()
    ref = max(1.0, vals[int(len(vals) * 0.7)] if vals else 1.0)
    _shift_ref_cache[key] = ref
    return ref


def _bucket_reference(day_traffic: DayTraffic, graph: TrafficGraph, bucket: int) -> float:
    key = (id(graph), id(day_traffic), bucket)
    if key not in _bucket_ref_cache:
        vals = sorted(
            _weighted_bucket(day_traffic, weights, bucket)
            for weights in _node_edge_weights(graph)
        )
        _bucket_ref_cache[key] = max(
            1.0, vals[int(len(vals) * 0.7)] if vals else 1.0
        )
    return _bucket_ref_cache[key]


# --------------------------------------------------------------------------- #
# Graph loading + validation
# --------------------------------------------------------------------------- #
def validate_graph(raw: dict) -> list[str]:
    """Return a list of human-readable problems; empty list means valid.

    Kept separate from load_graph so content tests can assert on it directly.
    """
    problems: list[str] = []
    nodes = raw.get("nodes", {})
    zone_types = set(content.traffic_profiles()["zone_type_multiplier"])

    for e in raw.get("edges", []):
        a, b = e.get("a"), e.get("b")
        if a not in nodes:
            problems.append(f"edge references unknown node {a}")
        if b not in nodes:
            problems.append(f"edge references unknown node {b}")
        if a == b:
            problems.append(f"self-loop edge on {a}")

    meta = raw.get("meta", {})
    ww, wh = meta.get("world_w", 800), meta.get("world_h", 600)
    for nid, rec in nodes.items():
        x, y = rec["pos"]
        if not (0 <= x <= ww and 0 <= y <= wh):
            problems.append(f"node {nid} pos {rec['pos']} outside world {ww}x{wh}")
        if rec.get("kind") == "zone" and rec.get("zone") not in zone_types:
            problems.append(f"zone {nid} has unknown profile {rec.get('zone')}")

    return problems


def load_graph() -> TrafficGraph:
    """Build (and cache) the TrafficGraph from content. Raises on invalid data."""
    global _graph
    if _graph is not None:
        return _graph

    raw = content.traffic_map()
    problems = validate_graph(raw)
    if problems:
        raise ValueError("traffic_map.json invalid:\n  " + "\n  ".join(problems))

    node_ids = list(raw["nodes"])
    node_index = {nid: i for i, nid in enumerate(node_ids)}
    nodes = raw["nodes"]
    pos = [tuple(nodes[nid]["pos"]) for nid in node_ids]
    kinds = [nodes[nid]["kind"] for nid in node_ids]
    walk_ppm = raw["meta"]["walk_px_per_min"]

    edges, lengths, minutes, polylines, cumlens = [], [], [], [], []
    for e in raw["edges"]:
        ai, bi = node_index[e["a"]], node_index[e["b"]]
        line = [pos[ai], *[tuple(p) for p in e.get("via", [])], pos[bi]]
        if ai > bi:
            ai, bi = bi, ai
            # Edge indices are canonicalized for stable traversal, so keep the
            # geometry in that same direction. Otherwise a->b `via` points get
            # joined to b->a endpoints and draw as impossible block-spanning loops.
            line.reverse()
        cl = [0.0]
        for i in range(len(line) - 1):
            cl.append(cl[-1] + math.dist(line[i], line[i + 1]))
        edges.append((ai, bi))
        polylines.append(line)
        cumlens.append(cl)
        lengths.append(cl[-1])
        minutes.append(max(0.5, cl[-1] / walk_ppm))

    adj: list = [[] for _ in node_ids]
    for ei, (ai, bi) in enumerate(edges):
        adj[ai].append((bi, ei))
        adj[bi].append((ai, ei))

    sources = [i for i, k in enumerate(kinds) if k in ("subway", "bus", "gate")]
    zones = [i for i, k in enumerate(kinds) if k == "zone"]

    # An edge supplies every district it reaches, not only the one containing
    # its midpoint. This preserves traffic for compact districts such as Central
    # Park, whose road links begin in the district and then immediately leave it.
    hood_edges: dict = {h: [] for h in hoods.all_hoods()}
    for ei, cl in enumerate(cumlens):
        mid = _point_on(polylines[ei], cl, cl[-1] / 2)
        reached = {hoods.hood_at(polylines[ei][0]), hoods.hood_at(mid),
                   hoods.hood_at(polylines[ei][-1])}
        for hood in reached:
            hood_edges[hood].append(ei)

    _graph = TrafficGraph(
        node_ids=node_ids, node_index=node_index, nodes=nodes, pos=pos, kinds=kinds,
        edges=edges, lengths=lengths, minutes=minutes, polylines=polylines,
        cumlens=cumlens, adj=adj, sources=sources, zones=zones, hood_edges=hood_edges,
    )
    return _graph


# --------------------------------------------------------------------------- #
# Routing: jittered Dijkstra variants, precomputed paths
# --------------------------------------------------------------------------- #
def _dijkstra(graph: TrafficGraph, src: int, weights: list) -> tuple[list, list]:
    n = len(graph.node_ids)
    dist = [_INF] * n
    pred: list = [None] * n
    dist[src] = 0.0
    pq = [(0.0, src)]
    while pq:
        d, u = heapq.heappop(pq)
        if d > dist[u]:
            continue
        for v, ei in graph.adj[u]:
            nd = d + weights[ei]
            if nd < dist[v]:
                dist[v] = nd
                pred[v] = (u, ei)
                heapq.heappush(pq, (nd, v))
    return dist, pred


def _path_edges(graph: TrafficGraph, pred: list, src: int, dst: int) -> list:
    """Reconstruct src->dst as [(edge_idx, forward_bool)]; forward means a->b."""
    seq = []
    cur = dst
    while cur != src:
        p = pred[cur]
        if p is None:
            return []  # unreachable
        prev, ei = p
        forward = graph.edges[ei][0] == prev  # traversing prev->cur
        seq.append((ei, forward))
        cur = prev
    seq.reverse()
    return seq


def route_table(graph: TrafficGraph, seed: int, k: int = K_VARIANTS) -> dict:
    """Cached per (seed, k). Precomputes, between every pair of source/zone hubs:
    plain travel-time (for the gravity model) and K jittered shortest paths.
    """
    key = (seed, k)
    if key in _routes:
        return _routes[key]

    origins = graph.sources + graph.zones
    dist = {}
    for o in origins:
        d, _ = _dijkstra(graph, o, graph.minutes)
        dist[o] = d

    paths: dict = {}
    for v in range(k):
        jr = random.Random(f"{seed}:routes:{v}")
        w = [m * jr.uniform(JITTER_LO, JITTER_HI) for m in graph.minutes]
        for o in origins:
            _, pred = _dijkstra(graph, o, w)
            for t in origins:
                if t != o:
                    paths[(o, t, v)] = _path_edges(graph, pred, o, t)

    _routes[key] = {"dist": dist, "paths": paths, "origins": origins}
    return _routes[key]


# --------------------------------------------------------------------------- #
# Day-to-day variety: weather + random events
# --------------------------------------------------------------------------- #
def weather_for_day(day: int, seed: int) -> str:
    """Authored campaign days use their level's weather; other days are seeded."""
    if 1 <= day <= content.num_days():
        return content.day(day).get("weather", "sunny")
    r = random.Random(f"{seed}:weather:{day}")
    return r.choices(["sunny", "cloudy", "rain"], [0.5, 0.3, 0.2])[0]


def roll_events(graph: TrafficGraph, rng: random.Random) -> list:
    """15% chance of one event that dents/spikes volume (never changes routes)."""
    if rng.random() > 0.15:
        return []
    if rng.random() < 0.5:
        subs = [i for i in graph.sources if graph.kinds[i] == "subway"]
        node = graph.node_ids[rng.choice(subs)]
        label = graph.nodes[node].get("label", node)
        return [{"type": "station_closure", "node": node, "label": f"{label} closed"}]
    parks = [i for i in graph.zones
             if graph.nodes[graph.node_ids[i]]["zone"] in ("park", "tourist")]
    node = graph.node_ids[rng.choice(parks)]
    return [{"type": "parade", "node": node, "label": "Street fair / parade"}]


# --------------------------------------------------------------------------- #
# The per-day batch simulation
# --------------------------------------------------------------------------- #
def _bell(b: float, c: float, w: float) -> float:
    return math.exp(-((b - c) / w) ** 2)


def _day_key(day: int) -> str:
    return ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[(day - 1) % 7]


def _day_group(day: int) -> str:
    profiles = content.traffic_profiles()
    return profiles["day_groups"][_day_key(day)]


def _arrival_mult(kind: str, b: int, day: int) -> float:
    """Transit/gate arrivals. Gates are flatter; buses carry a little less."""
    curve = content.traffic_profiles()["transit"][_day_group(day)]
    m = curve[min(23, b // 4)]
    if kind == "gate":
        return 0.45 + 0.65 * m
    if kind == "bus":
        return 0.78 * m
    return m


def _source_base(graph: TrafficGraph, idx: int) -> float:
    rec = graph.nodes[graph.node_ids[idx]]
    kind = graph.kinds[idx]
    if kind == "subway":
        return rec["riders_per_train"] * BUCKET_MIN / rec["headway_min"]
    if kind == "bus":
        return rec["riders_per_bus"] * BUCKET_MIN / rec["headway_min"]
    if kind == "gate":
        return rec["walkons_per_hour"] / (60 / BUCKET_MIN)
    return 0.0


def _activity_mult(graph: TrafficGraph, z: int, b: int, day: int, weather: str) -> float:
    """Hourly attraction of a zone from its district character and land use."""
    rec = graph.nodes[graph.node_ids[z]]
    ztype = rec["zone"]
    hood = hoods.hood_of(graph.pos[z])
    profiles = content.traffic_profiles()
    curve = profiles["activity_profiles"][hood["activity_profile"]][_day_group(day)]
    m = curve[min(23, b // 4)] * hood.get("activity_scale", 1.0)
    m *= profiles["zone_type_multiplier"].get(ztype, 1.0)
    if weather == "rain":
        m *= {"park": 0.5, "tourist": 0.6, "food": 0.9}.get(ztype, 1.0)
    elif weather == "sunny":
        m *= {"park": 1.1, "tourist": 1.1}.get(ztype, 1.0)
    return max(0.01, m)


def simulate_day(graph: TrafficGraph, routes: dict, day: int, seed: int,
                 weather: str | None = None, events: list | None = None) -> DayTraffic:
    """Simulate one day of pedestrian flow. Deterministic given (seed, day).

    weather/events default to the seeded roll; pass them explicitly in tests.
    """
    rng = random.Random(f"{seed}:traffic:{day}")
    if weather is None:
        weather = weather_for_day(day, seed)
    if events is None:
        events = roll_events(graph, rng)

    dist = routes["dist"]
    paths = routes["paths"]
    minutes = graph.minutes
    n_edges = len(graph.edges)
    flows = [[[0.0, 0.0] for _ in range(n_edges)] for _ in range(NUM_BUCKETS)]
    zone_in = {z: [0.0] * NUM_BUCKETS for z in graph.zones}

    parade_nodes = {e["node"] for e in events if e["type"] == "parade"}
    closed = {graph.node_index[e["node"]] for e in events
              if e["type"] == "station_closure"}
    # a closed station hands half its riders to the nearest open station
    src_scale = {s: 1.0 for s in graph.sources}
    open_subs = [i for i in graph.sources
                 if graph.kinds[i] == "subway" and i not in closed]
    for c in closed:
        src_scale[c] = 0.0
        if open_subs:
            nearest = min(open_subs, key=lambda s: dist[s][c])
            src_scale[nearest] += 0.5

    def parade_boost(z: int) -> float:
        return 2.5 if graph.node_ids[z] in parade_nodes else 1.0

    def walk(o: int, t: int, count: float, b0: int, v: int) -> int:
        """Add a cohort of `count` walking o->t (variant v) from bucket b0.
        Returns the arrival bucket."""
        path = paths.get((o, t, v))
        if not path:
            return b0
        b, cum = b0, 0.0
        for edge_idx, forward in path:
            flows[min(b, NUM_BUCKETS - 1)][edge_idx][0 if forward else 1] += count
            cum += minutes[edge_idx]
            b = min(b0 + int(cum // BUCKET_MIN), NUM_BUCKETS - 1)
        return b

    # --- precompute pruned destination split per (source, hour) ---
    split_cache: dict = {}

    def dest_split(o: int, bucket: int) -> list:
        ckey = (o, bucket // 4)
        cached = split_cache.get(ckey)
        if cached is not None:
            return cached
        weights = []
        for z in graph.zones:
            ztype = graph.nodes[graph.node_ids[z]]["zone"]
            size = graph.nodes[graph.node_ids[z]]["size"]
            d = dist[o][z]
            if d >= _INF:
                continue
            w = (_activity_mult(graph, z, bucket, day, weather) * size
                 * parade_boost(z) / (1 + (d / 25) ** 2))
            if w > 0:
                weights.append((z, w))
        total = sum(w for _, w in weights)
        if total <= 0:
            split_cache[ckey] = []
            return []
        pruned = [(z, w / total) for z, w in weights if w / total >= 0.02]
        ptot = sum(s for _, s in pruned) or 1.0
        pruned = [(z, s / ptot) for z, s in pruned]
        split_cache[ckey] = pruned
        return pruned

    # --- layer 1: inbound (transit/gate arrivals fan out to zones) ---
    for s in graph.sources:
        base = _source_base(graph, s) * src_scale[s]
        if base <= 0:
            continue
        kind = graph.kinds[s]
        for b in range(NUM_BUCKETS):
            vol = base * _arrival_mult(kind, b, day) * rng.uniform(0.85, 1.15)
            if vol < 0.5:
                continue
            for z, share in dest_split(s, b):
                cnt = vol * share
                for v in range(K_VARIANTS):
                    cv = cnt * VARIANT_SPLIT[v]
                    arr = walk(s, z, cv, b, v)
                    zone_in[z][arr] += cv

    # --- layer 2: lunch out-and-back from office zones ---
    lunch_buckets = list(range(LUNCH_START, LUNCH_END))
    lunch_bells = [_bell(b, (LUNCH_START + LUNCH_END) / 2, 3.0) for b in lunch_buckets]
    lb_total = sum(lunch_bells) or 1.0
    for o in graph.zones:
        if graph.nodes[graph.node_ids[o]]["zone"] != "office":
            continue
        morning_pop = sum(zone_in[o][:LUNCH_START])
        lunch_total = 0.70 * morning_pop  # this is a lunch-truck game — midday matters
        if lunch_total < 1:
            continue
        dests = []
        for z in graph.zones:
            zt = graph.nodes[graph.node_ids[z]]["zone"]
            if zt not in ("food", "park") or z == o:
                continue
            d = dist[o][z]
            if d >= _INF:
                continue
            pull = 10.0 if zt == "food" else 3.0
            dests.append((z, pull * graph.nodes[graph.node_ids[z]]["size"]
                          * parade_boost(z) / (1 + (d / 20) ** 2)))
        dtot = sum(w for _, w in dests)
        if dtot <= 0:
            continue
        for bi, b in enumerate(lunch_buckets):
            trips = lunch_total * lunch_bells[bi] / lb_total
            for z, w in dests:
                cnt = trips * w / dtot
                for v in range(K_VARIANTS):
                    cv = cnt * VARIANT_SPLIT[v]
                    arr = walk(o, z, cv, b, v)          # out to lunch
                    walk(z, o, cv, min(arr + 2, NUM_BUCKETS - 1), v)  # back to work

    # --- layer 3: all-day departures back to transit ---
    # A rolling population produces return trips throughout the day.  A baseline
    # tied to current activity accounts for people whose inbound leg occurred
    # before midnight (especially important for Friday/Saturday nightlife).
    exit_sources = [s for s in graph.sources if graph.kinds[s] in ("subway", "gate")]
    for o in graph.zones:
        size = graph.nodes[graph.node_ids[o]]["size"]
        for b in range(NUM_BUCKETS):
            recent = sum(zone_in[o][max(0, b - 12):b + 1])
            now = _activity_mult(graph, o, b, day, weather)
            nxt = _activity_mult(graph, o, min(NUM_BUCKETS - 1, b + 4), day, weather)
            drain = max(0.0, now - nxt)
            trips = 0.035 * recent + size * (1.5 * now + 5.0 * drain)
            if trips < 0.5:
                continue
            outs = []
            for s in exit_sources:
                d = dist[o][s]
                if d < _INF:
                    outs.append((s, _source_base(graph, s) / (1 + (d / 25) ** 2)))
            otot = sum(w for _, w in outs)
            if otot <= 0:
                continue
            for s, w in outs:
                cnt = trips * w / otot
                for v in range(K_VARIANTS):
                    walk(o, s, cnt * VARIANT_SPLIT[v], b, v)

    # --- layer 4: local amenity trips between districts ---
    # Lunch, shopping, parks and nightlife are not simply station-to-zone commutes.
    # Small cross-zone cohorts keep mixed and nightlife districts active after the
    # office commute has faded.
    for b in range(NUM_BUCKETS):
        for o in graph.zones:
            origin_activity = _activity_mult(graph, o, b, day, weather)
            origin_size = graph.nodes[graph.node_ids[o]]["size"]
            for z, share in dest_split(o, b):
                if z == o:
                    continue
                ztype = graph.nodes[graph.node_ids[z]]["zone"]
                purpose = 1.8 if ztype == "food" else 1.25 if ztype in ("park", "tourist") else 0.65
                cnt = origin_size * origin_activity * purpose * share
                if cnt < 0.15:
                    continue
                for v in range(K_VARIANTS):
                    walk(o, z, cnt * VARIANT_SPLIT[v], b, v)

    for b in range(NUM_BUCKETS):
        for f in flows[b]:
            f[0] = round(f[0], 2)
            f[1] = round(f[1], 2)

    dt = DayTraffic(day=day, weather=weather, events=events, flows=flows, hood_foot={})
    dt.hood_foot = hood_foot(dt, graph)   # per-district summary for the trends
    return dt


# --------------------------------------------------------------------------- #
# History management + demand coupling
# --------------------------------------------------------------------------- #
def ensure_history(run, through_day: int | None = None) -> None:
    """Idempotent: simulate missing days through today (or an overnight endpoint).

    History fills organically — day 1 produces only day 1, so the review UI has
    no trend to show until the player has finished a day.
    """
    graph = load_graph()
    routes = route_table(graph, run.seed)
    through = run.day if through_day is None else max(run.day, through_day)
    cutoff = max(1, through - (KEEP_DAYS - 1))
    for d in range(cutoff, through + 1):
        if d not in run.traffic_history:
            run.traffic_history[d] = simulate_day(graph, routes, d, run.seed)
    for d in [d for d in run.traffic_history if d < cutoff]:
        del run.traffic_history[d]


def ensure_shift_history(run) -> None:
    end_day = ((run.day - 1) * 1440 + run.work_start_min + run.work_duration_min) // 1440 + 1
    ensure_history(run, through_day=end_day)


def spot_stats(history: dict, graph: TrafficGraph, pos, day: int,
               start_min: int = 11 * 60, duration_min: int = 195) -> dict:
    """How good is this curb? {'foot','ref','ratio','demand','contested'}.

    `foot` is traffic walking past during the selected shift, `ref` the same
    window's benchmark pitch, and `demand` the district's base character scaled
    by how the spot compares. A spot well above the benchmark draws rival trucks.
    """
    base = hoods.hood_of(pos).get("demand_base", 1.0)
    # The selected current-day clock window is the primary signal. Previous
    # same-weekday observations are blended only when available.
    windows = [(1.0, day), (0.25, day - 7)]
    num = den = rnum = 0.0
    for w, d in windows:
        if d < 1 or d not in history:
            continue
        foot = foot_for_shift(history, graph, pos, d, start_min, duration_min)["total"]
        ref = spot_reference_shift(history, graph, d, start_min, duration_min)
        num += w * foot
        rnum += w * ref
        den += w
    if den <= 0:
        return {"foot": 0.0, "ref": 0.0, "ratio": 1.0,
                "demand": max(DEMAND_LO, min(DEMAND_HI, base)), "contested": False}
    foot, ref = num / den, max(1.0, rnum / den)
    ratio = foot / ref
    demand = max(DEMAND_LO, min(DEMAND_HI, base * (0.75 + 0.25 * ratio)))
    return {"foot": foot, "ref": ref, "ratio": ratio, "demand": demand,
            "contested": ratio >= CONTESTED_RATIO}


def spot_location(run, graph: TrafficGraph | None = None) -> dict:
    """The 'location' dict ServiceScene consumes, synthesized from the parked
    spot: the district supplies the crowd, the streets supply the demand.
    """
    graph = graph or load_graph()
    pos = run.park_pos
    if pos is None:
        hood = next(iter(hoods.all_hoods().values()))
        return {"name": hood["name"], "crowd": hood["crowd"],
                "demand_multiplier": 1.0, "rival_contested": False, "hood": None}
    hood_id = hoods.hood_at(pos)
    hood = hoods.all_hoods()[hood_id]
    ensure_shift_history(run)
    st = spot_stats(run.traffic_history, graph, pos, run.day,
                    run.work_start_min, run.work_duration_min)
    return {"name": hood["name"], "crowd": hood["crowd"],
            "demand_multiplier": st["demand"], "rival_contested": st["contested"],
            "hood": hood_id}


# --------------------------------------------------------------------------- #
# UI-facing read helpers
# --------------------------------------------------------------------------- #
def bucket_label(b) -> str:
    """Bucket index -> 24-hour clock label."""
    b = max(0, min(NUM_BUCKETS - 1, int(b)))
    total = DAY_START_HOUR * 60 + b * BUCKET_MIN
    h, m = divmod(total, 60)
    return f"{h:02d}:{m:02d}"


def minute_bucket(minute_of_day: int) -> int:
    return (int(minute_of_day) % 1440) // BUCKET_MIN


_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def weekday_label(day: int) -> str:
    """Campaign day number -> weekday (day 1 = Monday)."""
    return _WEEKDAYS[(day - 1) % 7]


def hood_trend(history: dict, hood_id: str, days: int = 7,
               end_day: int | None = None, key: str = "total") -> list:
    """[(day, foot)] ascending for a district over the last `days` recorded."""
    if not history:
        return []
    end = end_day if end_day is not None else max(history)
    out = []
    for d in range(end - days + 1, end + 1):
        dt = history.get(d)
        if dt and hood_id in dt.hood_foot:
            out.append((d, dt.hood_foot[hood_id][key]))
    return out


def spot_trend(history: dict, graph: TrafficGraph, pos, days: int = 7,
               end_day: int | None = None, key: str = "window") -> list:
    """[(day, foot)] ascending for one exact curb — the parked spot's history."""
    if not history or pos is None:
        return []
    end = end_day if end_day is not None else max(history)
    out = []
    for d in range(end - days + 1, end + 1):
        dt = history.get(d)
        if dt:
            out.append((d, foot_at(dt, graph, pos)[key]))
    return out


def sample_edges(graph: TrafficGraph, day_traffic: DayTraffic, bucket,
                 k: int, rng: random.Random) -> list:
    """Weighted sample of k edges for a bucket, biased to flow; returns
    [(edge_idx, forward_bool)] for placing ambient dots."""
    b = max(0, min(NUM_BUCKETS - 1, int(bucket)))
    flows_b = day_traffic.flows[b]
    weights = [f[0] + f[1] for f in flows_b]
    if sum(weights) <= 0:
        return []
    out = []
    for ei in rng.choices(range(len(weights)), weights, k=k):
        fwd, rev = flows_b[ei]
        total = fwd + rev
        forward = rng.random() < (fwd / total if total > 0 else 0.5)
        out.append((ei, forward))
    return out
