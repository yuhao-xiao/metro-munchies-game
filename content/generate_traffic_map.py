"""Generate content/traffic_map.json — the NYC street graph, in map-image coords.

Nodes are hand-placed near real landmarks in the stylized map's pixel space
(game/assets/images/map/nyc_map.png, 1400x764 world), then snapped to the nearest
road pixel so they sit on streets. Edges are an explicit, hand-authored list, and
each one is ROUTED ALONG THE MAP'S ROAD PIXELS with A* (water heavily penalized,
so river crossings follow the drawn bridges); the resulting street-following
polyline is stored as `via` waypoints, which the game uses for heat drawing and
for walking the ambient dots. Writes _overlay.png for visual QA.

Run:  py -3.12 content/generate_traffic_map.py   (generator-only deps: numpy, pillow)
"""
import heapq
import json
import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
MAP_PNG = ROOT / "game" / "assets" / "images" / "map" / "nyc_map.png"
WORLD_W, WORLD_H = 1400, 764
WALK_PX_PER_MIN = 16.0

# id -> (x, y, kind, extra)
NODES = {
    # --- Manhattan ---
    "z_park":            (600, 172, "zone", {"zone": "park", "size": 1.6}),
    "a_park":            (556, 298, "intersection", {}),
    "gate_park":         (512, 256, "gate", {"walkons_per_hour": 26}),
    "x_uws":             (470, 246, "intersection", {}),
    "x_ues":             (688, 264, "intersection", {}),
    "z_tourist_times":   (460, 340, "zone", {"zone": "tourist", "size": 1.3}),
    "sub_times":         (486, 352, "subway", {"riders_per_train": 46, "headway_min": 5, "label": "Times Sq"}),
    "bus_mid":           (534, 324, "bus", {"riders_per_bus": 8, "headway_min": 12}),
    "sub_grand":         (556, 366, "subway", {"riders_per_train": 42, "headway_min": 6, "label": "Grand Central"}),
    "z_office_mid":      (524, 392, "zone", {"zone": "office", "size": 1.5}),
    "z_food_mid":        (566, 402, "zone", {"zone": "food", "size": 1.1}),
    "a_midtown":         (490, 388, "intersection", {}),
    "x_hell":            (414, 348, "intersection", {}),
    "sub_herald":        (462, 408, "subway", {"riders_per_train": 30, "headway_min": 7, "label": "34 St-Herald"}),
    "x_mid_w":           (430, 404, "intersection", {}),
    "x_murray":          (566, 424, "intersection", {}),
    "a_union":           (450, 458, "intersection", {}),
    "sub_union":         (472, 464, "subway", {"riders_per_train": 36, "headway_min": 6, "label": "Union Sq"}),
    "z_food_union":      (490, 450, "zone", {"zone": "food", "size": 1.4}),
    "z_res_east":        (548, 468, "zone", {"zone": "residential", "size": 1.1}),
    "x_chelsea":         (410, 468, "intersection", {}),
    "x_low":             (454, 508, "intersection", {}),
    "bus_low":           (500, 498, "bus", {"riders_per_bus": 7, "headway_min": 13}),
    "x_soho":            (436, 516, "intersection", {}),
    "x_les":             (506, 512, "intersection", {}),
    "sub_fulton":        (436, 554, "subway", {"riders_per_train": 26, "headway_min": 8, "label": "Fulton St"}),
    "z_office_fidi":     (454, 538, "zone", {"zone": "office", "size": 1.2}),
    "a_fidi":            (426, 568, "intersection", {}),
    "z_tourist_seaport": (478, 586, "zone", {"zone": "tourist", "size": 1.0}),
    "gate_fidi":         (444, 606, "gate", {"walkons_per_hour": 18}),
    # --- Brooklyn / Queens ---
    "x_bk_williamsburg": (640, 567, "intersection", {}),
    "x_bk_manhattan":    (654, 592, "intersection", {}),
    "x_bk_dumbo":        (641, 608, "intersection", {}),
    "x_bk_br":           (612, 598, "intersection", {}),
    "x_bk_court":        (679, 660, "intersection", {}),
    "a_brooklyn":        (700, 618, "intersection", {}),
    "x_bk_flatbush_n":   (737, 640, "intersection", {}),
    "z_food_bk":         (742, 676, "zone", {"zone": "food", "size": 1.25,
                                             "label": "Downtown Brooklyn"}),
    "sub_atlantic":      (778, 650, "subway", {"riders_per_train": 22, "headway_min": 9, "label": "Atlantic Av"}),
    "z_arena_bk":        (792, 663, "zone", {"zone": "tourist", "size": 1.35,
                                             "label": "Atlantic Arena"}),
    "gate_bk":           (858, 632, "gate", {"walkons_per_hour": 16}),
    "z_res_bk":          (912, 664, "zone", {"zone": "residential", "size": 1.3}),
    "x_bk_s":            (806, 700, "intersection", {}),
    "x_bk_flatbush_c":   (740, 678, "intersection", {}),
    "x_bk_atlantic":     (805, 669, "intersection", {}),
    "x_bk_bedford":      (763, 576, "intersection", {}),
    "x_bk_bushwick":     (824, 567, "intersection", {}),
    "x_bk_prospect_w":   (863, 693, "intersection", {}),
    "z_prospect_park":   (915, 694, "zone", {"zone": "park", "size": 1.4,
                                             "label": "Prospect Park"}),
    "x_bk_prospect_s":   (915, 725, "intersection", {}),
    "x_bk_prospect_e":   (979, 693, "intersection", {}),
    "x_bk_crown":        (1030, 670, "intersection", {}),
    "x_bk_south":        (780, 720, "intersection", {}),
    "x_bk_redhook":      (650, 720, "intersection", {}),
    "x_bk_e":            (992, 620, "intersection", {}),
    "z_green_bk":        (1036, 544, "zone", {"zone": "park", "size": 1.0}),
    "x_qns1":            (772, 452, "intersection", {}),
    "gate_qns":          (846, 470, "gate", {"walkons_per_hour": 18}),
    "x_qns2":            (896, 408, "intersection", {}),
}

EDGES = [
    # around Central Park
    ("z_park", "a_park"), ("a_park", "gate_park"), ("gate_park", "sub_times"),
    ("gate_park", "x_uws"), ("x_uws", "sub_times"), ("x_uws", "x_hell"),
    ("z_park", "x_ues"), ("x_ues", "bus_mid"),
    # Midtown lattice
    ("a_park", "bus_mid"), ("bus_mid", "sub_grand"), ("z_park", "bus_mid"),
    ("sub_times", "z_tourist_times"), ("sub_times", "a_midtown"), ("sub_times", "sub_grand"),
    ("sub_grand", "z_office_mid"), ("z_office_mid", "z_food_mid"), ("z_office_mid", "a_midtown"),
    ("a_midtown", "sub_herald"), ("sub_herald", "x_mid_w"), ("a_midtown", "z_food_mid"),
    ("x_hell", "x_mid_w"), ("x_hell", "z_tourist_times"),
    ("sub_grand", "x_murray"), ("x_murray", "z_res_east"), ("x_murray", "z_food_mid"),
    # Union Square / lower midtown
    ("sub_herald", "a_union"), ("x_mid_w", "a_union"),
    ("a_union", "sub_union"), ("sub_union", "z_food_union"), ("a_union", "z_res_east"),
    ("z_food_union", "z_res_east"),
    ("x_chelsea", "x_mid_w"), ("x_chelsea", "a_union"), ("x_chelsea", "x_soho"),
    # downtown
    ("a_union", "x_low"), ("x_low", "bus_low"), ("bus_low", "z_res_east"),
    ("x_soho", "x_low"), ("x_soho", "sub_fulton"),
    ("x_les", "bus_low"), ("x_les", "z_tourist_seaport"),
    ("x_low", "sub_fulton"), ("sub_fulton", "z_office_fidi"),
    ("z_office_fidi", "a_fidi"), ("x_low", "z_office_fidi"), ("a_fidi", "sub_fulton"),
    ("a_fidi", "z_tourist_seaport"), ("z_tourist_seaport", "gate_fidi"),
    # bridges across the East River
    ("a_fidi", "x_bk_br"), ("z_tourist_seaport", "x_bk_br"), ("z_res_east", "x_qns1"),
    # Brooklyn
    ("x_bk_williamsburg", "x_bk_manhattan"), ("x_bk_manhattan", "x_bk_br"),
    ("x_bk_br", "x_bk_dumbo"), ("x_bk_dumbo", "x_bk_court"),
    ("x_bk_court", "a_brooklyn"), ("x_bk_manhattan", "x_bk_bedford"),
    ("a_fidi", "x_bk_manhattan"), ("z_tourist_seaport", "x_bk_dumbo"),
    ("x_bk_br", "a_brooklyn"), ("a_brooklyn", "sub_atlantic"), ("a_brooklyn", "gate_bk"),
    ("a_brooklyn", "x_bk_flatbush_n"), ("x_bk_court", "x_bk_flatbush_n"),
    ("x_bk_flatbush_n", "x_bk_flatbush_c"), ("x_bk_flatbush_n", "x_bk_bedford"),
    ("x_bk_flatbush_c", "z_food_bk"), ("z_food_bk", "sub_atlantic"),
    ("sub_atlantic", "z_arena_bk"), ("z_arena_bk", "x_bk_atlantic"),
    ("sub_atlantic", "gate_bk"), ("gate_bk", "z_res_bk"), ("z_res_bk", "x_bk_e"),
    ("x_bk_e", "z_green_bk"), ("x_bk_s", "sub_atlantic"), ("x_bk_s", "z_res_bk"),
    ("sub_atlantic", "x_bk_atlantic"), ("x_bk_atlantic", "x_bk_s"),
    ("x_bk_s", "x_bk_prospect_w"), ("x_bk_prospect_w", "z_prospect_park"),
    ("z_prospect_park", "x_bk_prospect_s"), ("x_bk_prospect_s", "x_bk_prospect_e"),
    ("x_bk_prospect_e", "x_bk_e"), ("x_bk_prospect_e", "x_bk_crown"),
    ("x_bk_crown", "z_res_bk"), ("x_bk_crown", "x_bk_e"),
    ("x_bk_bedford", "x_bk_bushwick"), ("x_bk_bushwick", "z_green_bk"),
    ("x_bk_court", "x_bk_redhook"), ("x_bk_redhook", "x_bk_south"),
    ("x_bk_south", "x_bk_flatbush_c"), ("x_bk_redhook", "x_bk_dumbo"),
    # Queens + Queens-Brooklyn link
    ("x_qns1", "gate_qns"), ("gate_qns", "x_qns2"), ("x_qns1", "x_qns2"),
    ("gate_qns", "z_green_bk"),
]

PROFILES = {
    "office":      {"morning": 10.0, "midday": 3.0, "afternoon": 2.0, "evening": 0.5},
    "food":        {"morning": 1.0,  "midday": 10.0, "afternoon": 3.0, "evening": 3.0},
    "park":        {"morning": 2.0,  "midday": 3.0,  "afternoon": 5.0, "evening": 6.0},
    "tourist":     {"morning": 2.0,  "midday": 4.0,  "afternoon": 6.0, "evening": 6.0},
    "residential": {"morning": 1.0,  "midday": 1.0,  "afternoon": 3.0, "evening": 9.0},
}

LOCATION_ANCHORS = {
    "midtown_plaza": "a_midtown", "fidi_sidewalk": "a_fidi", "union_market": "a_union",
    "brooklyn_corner": "a_brooklyn", "park_entrance": "a_park",
}

_WATER = [(0x2b, 0x2f, 0x45), (0x27, 0x4b, 0x7a), (0x3a, 0x86, 0xc8), (0x6f, 0xb4, 0xe6)]
_ROAD = [(0xfb, 0xf3, 0xe0), (0xf0, 0xe0, 0xbd), (0xc4, 0xc9, 0xd2)]


def _mask(img, colors, tol):
    m = np.zeros(img.shape[:2], dtype=bool)
    for c in colors:
        m |= (np.abs(img - np.array(c)).sum(axis=2) < tol)
    return m


def snap(nodes, road, radius=20):
    ys, xs = np.where(road)
    pts = np.stack([xs, ys], axis=1)
    for r in nodes.values():
        x, y = r["pos"]
        near = pts[(np.abs(pts[:, 0] - x) <= radius) & (np.abs(pts[:, 1] - y) <= radius)]
        if len(near):
            d = (near[:, 0] - x) ** 2 + (near[:, 1] - y) ** 2
            r["pos"] = [int(near[d.argmin()][0]), int(near[d.argmin()][1])]


# ---------------------------------------------------------------------------
# Street-following edge routing: A* at FULL resolution over a cost grid where
# drawn road pixels are cheap, plain land is heavily penalized and water is
# near-forbidden — so paths sit on the streets instead of cutting across blocks.
# (Routing at half-res merged parallel streets into blobs and paths wandered.)
# The same grid is exported as nav_cost.png for the in-game graph editor.
# ---------------------------------------------------------------------------
# Land is dearer than road so paths hug streets, but NOT so dear that A* would
# rather loop a whole block than step over a 2px gap in the raster — that is what
# produced 5-7x detours that read on the map as a stray second network.
COST_ROAD, COST_NEAR, COST_LAND, COST_WATER = 1.0, 3.0, 12.0, 400.0
COST_LAND_RELAXED = 2.5   # fallback grid: keep off the water, stop fussing about curbs
MAX_DETOUR = 2.2          # routed length / straight-line length before we retry


def _dilate(mask):
    out = mask.copy()
    out[1:, :] |= mask[:-1, :]
    out[:-1, :] |= mask[1:, :]
    out[:, 1:] |= mask[:, :-1]
    out[:, :-1] |= mask[:, 1:]
    return out


def _cost_grid(img):
    """Full-resolution float cost grid + the class map used for the nav asset."""
    road = _mask(img, _ROAD, 44)
    water = _mask(img, _WATER, 30)
    near = _dilate(road) & ~road          # 1px shoulder bridges tiny raster gaps
    cls = np.full(road.shape, 2, dtype=np.uint8)   # 2 = land
    cls[water] = 3
    cls[near] = 1
    cls[road] = 0
    cost = np.choose(cls, [COST_ROAD, COST_NEAR, COST_LAND, COST_WATER]
                     ).astype(np.float32)
    return cost, cls


def _relaxed_cost_grid(cls):
    """Fallback grid for short local connectors across broken road pixels."""
    return np.choose(cls, [COST_ROAD, COST_NEAR, COST_LAND_RELAXED, COST_WATER]
                     ).astype(np.float32)


_SQ2 = math.sqrt(2.0)
_STEPS = ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
          (1, 1, _SQ2), (1, -1, _SQ2), (-1, 1, _SQ2), (-1, -1, _SQ2))


def _astar(cost, start, goal, margin=90):
    """Bounded 8-way A*; `cost` is a flat float list for speed."""
    H, W = cost.shape
    x0 = max(0, min(start[0], goal[0]) - margin)
    y0 = max(0, min(start[1], goal[1]) - margin)
    x1 = min(W - 1, max(start[0], goal[0]) + margin)
    y1 = min(H - 1, max(start[1], goal[1]) + margin)
    flat = cost[y0:y1 + 1, x0:x1 + 1].ravel().tolist()
    w = x1 - x0 + 1
    gx, gy = goal

    def h(x, y):
        dx, dy = abs(x - gx), abs(y - gy)
        return max(dx, dy) + (_SQ2 - 1) * min(dx, dy)

    si = (start[1] - y0) * w + (start[0] - x0)
    gi = (goal[1] - y0) * w + (goal[0] - x0)
    dist = {si: 0.0}
    prev = {}
    pq = [(h(*start), si, start[0], start[1])]
    while pq:
        f, i, x, y = heapq.heappop(pq)
        if i == gi:
            break
        d = dist[i]
        if f - h(x, y) > d + 1e-9:
            continue
        for dx, dy, step in _STEPS:
            nx, ny = x + dx, y + dy
            if not (x0 <= nx <= x1 and y0 <= ny <= y1):
                continue
            j = (ny - y0) * w + (nx - x0)
            nd = d + step * flat[j]
            if nd < dist.get(j, 1e18):
                dist[j] = nd
                prev[j] = (x, y)
                heapq.heappush(pq, (nd + h(nx, ny), j, nx, ny))
    if gi not in dist:
        return None
    path, cur = [goal], goal
    while cur != start:
        cur = prev[(cur[1] - y0) * w + (cur[0] - x0)]
        path.append(cur)
    path.reverse()
    return path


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


def _detour_ratio(points, a, b):
    """Polyline length divided by the endpoint chord length."""
    direct = math.dist(a, b)
    if direct <= 1e-6:
        return 1.0
    line = [a] + list(points) + [b]
    return sum(math.dist(p, q) for p, q in zip(line, line[1:])) / direct


def route_via(cost, relaxed_cost, a, b):
    """Street-following `via` waypoints for the path a->b (may be empty)."""
    start, goal = (int(a[0]), int(a[1])), (int(b[0]), int(b[1]))
    path = _astar(cost, start, goal)
    if path is None:
        return None
    if _detour_ratio(path[1:-1], a, b) > MAX_DETOUR:
        fallback = _astar(relaxed_cost, start, goal)
        if fallback is not None and _detour_ratio(fallback[1:-1], a, b) < \
                _detour_ratio(path[1:-1], a, b):
            path = fallback
    via = [[p[0], p[1]] for p in _rdp(path, 1.1)[1:-1]]
    via = [p for p in via
           if abs(p[0] - a[0]) + abs(p[1] - a[1]) > 4
           and abs(p[0] - b[0]) + abs(p[1] - b[1]) > 4]
    if len(via) > 48:
        idxs = np.linspace(0, len(via) - 1, 48).astype(int)
        via = [via[i] for i in idxs]
    return via


def check_connected(nodes, edges):
    adj = {n: set() for n in nodes}
    for a, b in edges:
        adj[a].add(b)
        adj[b].add(a)
    seen, st = {next(iter(nodes))}, [next(iter(nodes))]
    while st:
        n = st.pop()
        for m in adj[n]:
            if m not in seen:
                seen.add(m)
                st.append(m)
    missing = set(nodes) - seen
    if missing:
        print("WARNING disconnected:", missing)
    lonely = [n for n in nodes if not adj[n]]
    if lonely:
        print("WARNING no edges:", lonely)


def main():
    nodes = {nid: {"pos": [x, y], "kind": k, **extra}
             for nid, (x, y, k, extra) in NODES.items()}
    img = np.asarray(Image.open(MAP_PNG).convert("RGB"), dtype=np.int32)
    water = _mask(img, _WATER, 30)
    road = _mask(img, _ROAD, 44)

    snap(nodes, road)
    on_water = [nid for nid, r in nodes.items() if water[r["pos"][1], r["pos"][0]]]
    if on_water:
        print("WARNING on water after snap:", on_water)
    check_connected(nodes, EDGES)

    cost, cls = _cost_grid(img)
    relaxed_cost = _relaxed_cost_grid(cls)
    # nav grid for the in-game graph editor (it re-routes edges as you drag,
    # and the runtime has no numpy/PIL — a greyscale class map is enough)
    nav = (cls * 80).astype(np.uint8)   # 0 road / 80 near / 160 land / 240 water
    Image.fromarray(nav, "L").save(MAP_PNG.parent / "nav_cost.png")

    edge_records, unrouted, via_counts, over_detour = [], [], [], []
    for a, b in sorted((a, b) if a < b else (b, a) for a, b in EDGES):
        via = route_via(cost, relaxed_cost, nodes[a]["pos"], nodes[b]["pos"])
        if via is None:
            unrouted.append((a, b))
            via = []
        via_counts.append(len(via))
        rec = {"a": a, "b": b}
        if via:
            rec["via"] = via
        edge_records.append(rec)
        ratio = _detour_ratio(via, nodes[a]["pos"], nodes[b]["pos"])
        if ratio > MAX_DETOUR:
            over_detour.append((a, b, ratio))
    if unrouted:
        print("WARNING unrouted (straight chord):", unrouted)
    if over_detour:
        warning = [(a, b, round(ratio, 2)) for a, b, ratio in over_detour]
        print("WARNING over-detoured:", warning)
    routed = sum(1 for c in via_counts if c)
    max_detour = max(_detour_ratio(rec.get("via", []), nodes[rec["a"]]["pos"],
                                   nodes[rec["b"]]["pos"]) for rec in edge_records)
    print(f"nodes={len(nodes)} edges={len(edge_records)} "
          f"street-routed={routed}/{len(edge_records)} "
          f"avg_via={sum(via_counts)/len(via_counts):.1f} "
          f"max_detour={max_detour:.2f}")

    out = {
        "meta": {"bucket_minutes": 15, "num_buckets": 96, "day_start_hour": 0,
                 "walk_px_per_min": WALK_PX_PER_MIN, "world_w": WORLD_W, "world_h": WORLD_H,
                 "map_image": "assets/images/map/nyc_map.png"},
        "nodes": nodes,
        "edges": edge_records,
        "location_anchors": LOCATION_ANCHORS,
    }
    (ROOT / "content" / "traffic_map.json").write_text(json.dumps(out, indent=2))
    _overlay(nodes, edge_records, {(a, b) for a, b, _ in over_detour})
    print("wrote content/traffic_map.json + content/_overlay.png")


def _overlay(nodes, edge_records, over_detour=()):
    im = Image.open(MAP_PNG).convert("RGB").copy()
    d = ImageDraw.Draw(im)
    for e in edge_records:
        pa, pb = nodes[e["a"]]["pos"], nodes[e["b"]]["pos"]
        line = [tuple(pa)] + [tuple(p) for p in e.get("via", [])] + [tuple(pb)]
        color = (255, 220, 40) if (e["a"], e["b"]) in over_detour else (230, 40, 40)
        d.line(line, fill=color, width=3, joint="curve")
    anchors = set(LOCATION_ANCHORS.values())
    col = {"subway": (255, 120, 40), "bus": (60, 160, 255), "gate": (215, 215, 215),
           "intersection": (20, 20, 20), "zone": (60, 220, 90)}
    for nid, r in nodes.items():
        x, y = r["pos"]
        rad = 6 if r["kind"] in ("subway", "zone") else 4
        d.ellipse([x - rad, y - rad, x + rad, y + rad], fill=col[r["kind"]], outline=(0, 0, 0))
        if nid in anchors:
            d.ellipse([x - 11, y - 11, x + 11, y + 11], outline=(255, 220, 40), width=3)
        if r["kind"] in ("subway", "zone") or nid in anchors:
            d.text((x + 7, y - 5), nid, fill=(255, 255, 255))
    im.save(ROOT / "content" / "_overlay.png")


if __name__ == "__main__":
    main()
