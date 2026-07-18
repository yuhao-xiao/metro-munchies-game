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
    "x_bk_br":           (612, 598, "intersection", {}),
    "a_brooklyn":        (700, 618, "intersection", {}),
    "sub_atlantic":      (778, 650, "subway", {"riders_per_train": 22, "headway_min": 9, "label": "Atlantic Av"}),
    "gate_bk":           (858, 632, "gate", {"walkons_per_hour": 16}),
    "z_res_bk":          (912, 664, "zone", {"zone": "residential", "size": 1.3}),
    "x_bk_s":            (806, 700, "intersection", {}),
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
    ("x_bk_br", "a_brooklyn"), ("a_brooklyn", "sub_atlantic"), ("a_brooklyn", "gate_bk"),
    ("sub_atlantic", "gate_bk"), ("gate_bk", "z_res_bk"), ("z_res_bk", "x_bk_e"),
    ("x_bk_e", "z_green_bk"), ("x_bk_s", "sub_atlantic"), ("x_bk_s", "z_res_bk"),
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
# Street-following edge routing: A* over a half-resolution cost grid where
# road pixels are cheap, plain land is pricey, and water is nearly forbidden —
# so paths hug the drawn streets and cross rivers only on the drawn bridges.
# ---------------------------------------------------------------------------
def _cost_grid(img):
    road = _mask(img, _ROAD, 44)
    water = _mask(img, _WATER, 30)
    H2, W2 = road.shape[0] // 2, road.shape[1] // 2
    # OR-pool roads (keeps 2px streets alive), AND-pool water (keeps bridges dry)
    road_c = road[:H2 * 2, :W2 * 2].reshape(H2, 2, W2, 2).any(axis=(1, 3))
    water_c = water[:H2 * 2, :W2 * 2].reshape(H2, 2, W2, 2).all(axis=(1, 3))
    cost = np.full((H2, W2), 5.0, dtype=np.float32)
    cost[road_c] = 1.0
    cost[water_c & ~road_c] = 55.0
    return cost


_SQ2 = math.sqrt(2.0)


def _astar(cost, start, goal, margin=75):
    H, W = cost.shape
    x0 = max(0, min(start[0], goal[0]) - margin)
    y0 = max(0, min(start[1], goal[1]) - margin)
    x1 = min(W - 1, max(start[0], goal[0]) + margin)
    y1 = min(H - 1, max(start[1], goal[1]) + margin)
    w = x1 - x0 + 1

    def idx(x, y):
        return (y - y0) * w + (x - x0)

    def h(x, y):
        dx, dy = abs(x - goal[0]), abs(y - goal[1])
        return max(dx, dy) + (_SQ2 - 1) * min(dx, dy)

    dist = {idx(*start): 0.0}
    prev = {}
    pq = [(h(*start), start)]
    while pq:
        f, (x, y) = heapq.heappop(pq)
        if (x, y) == goal:
            break
        d = dist[idx(x, y)]
        if f - h(x, y) > d + 1e-9:
            continue
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                nx, ny = x + dx, y + dy
                if not (x0 <= nx <= x1 and y0 <= ny <= y1):
                    continue
                nd = d + (_SQ2 if dx and dy else 1.0) * cost[ny, nx]
                j = idx(nx, ny)
                if nd < dist.get(j, 1e18):
                    dist[j] = nd
                    prev[j] = (x, y)
                    heapq.heappush(pq, (nd + h(nx, ny), (nx, ny)))
    if idx(*goal) not in dist:
        return None
    path, cur = [goal], goal
    while cur != start:
        cur = prev[idx(*cur)]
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


def route_via(cost, a, b):
    """Fine-pixel `via` waypoints for the street path a->b (may be empty)."""
    path = _astar(cost, (a[0] // 2, a[1] // 2), (b[0] // 2, b[1] // 2))
    if path is None:
        return None
    pts = _rdp(path, 1.5)
    via = [[p[0] * 2 + 1, p[1] * 2 + 1] for p in pts[1:-1]]
    via = [p for p in via
           if abs(p[0] - a[0]) + abs(p[1] - a[1]) > 6
           and abs(p[0] - b[0]) + abs(p[1] - b[1]) > 6]
    if len(via) > 40:
        idxs = np.linspace(0, len(via) - 1, 40).astype(int)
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

    cost = _cost_grid(img)
    edge_records, unrouted, via_counts = [], [], []
    for a, b in sorted((a, b) if a < b else (b, a) for a, b in EDGES):
        via = route_via(cost, nodes[a]["pos"], nodes[b]["pos"])
        if via is None:
            unrouted.append((a, b))
            via = []
        via_counts.append(len(via))
        rec = {"a": a, "b": b}
        if via:
            rec["via"] = via
        edge_records.append(rec)
    if unrouted:
        print("WARNING unrouted (straight chord):", unrouted)
    routed = sum(1 for c in via_counts if c)
    print(f"nodes={len(nodes)} edges={len(edge_records)} "
          f"street-routed={routed}/{len(edge_records)} "
          f"avg_via={sum(via_counts)/len(via_counts):.1f}")

    out = {
        "meta": {"bucket_minutes": 15, "num_buckets": 48, "day_start_hour": 7,
                 "walk_px_per_min": WALK_PX_PER_MIN, "world_w": WORLD_W, "world_h": WORLD_H,
                 "map_image": "assets/images/map/nyc_map.png"},
        "profiles": PROFILES, "nodes": nodes,
        "edges": edge_records,
        "location_anchors": LOCATION_ANCHORS,
    }
    (ROOT / "content" / "traffic_map.json").write_text(json.dumps(out, indent=2))
    _overlay(nodes, edge_records)
    print("wrote content/traffic_map.json + content/_overlay.png")


def _overlay(nodes, edge_records):
    im = Image.open(MAP_PNG).convert("RGB").copy()
    d = ImageDraw.Draw(im)
    for e in edge_records:
        pa, pb = nodes[e["a"]]["pos"], nodes[e["b"]]["pos"]
        line = [tuple(pa)] + [tuple(p) for p in e.get("via", [])] + [tuple(pb)]
        d.line(line, fill=(230, 40, 40), width=3, joint="curve")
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
