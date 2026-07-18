"""Validate the JSON content cross-references and that every asset path exists.

These run headless (no pygame) and guard against data typos — a mistyped
ingredient id or a missing sprite would otherwise only surface mid-rush.
"""

import os

import content


def _exists(rel: str) -> bool:
    return os.path.isfile(content.asset_path(rel))


def test_all_content_files_load():
    assert content.trucks() and content.recipes() and content.ingredients()
    assert content.customers() and content.suppliers() and content.locations()
    for n in (1, 2, 3):
        assert content.day(n)["day"] == n


def test_recipe_ingredients_exist():
    ings = content.ingredients()
    for rid, r in content.recipes().items():
        assert _exists(r["sprite"]), f"{rid} sprite missing"
        for ing in r["ingredients"]:
            assert ing in ings, f"{rid} references unknown ingredient {ing}"


def test_ingredient_sprites_exist():
    for iid, i in content.ingredients().items():
        assert _exists(i["sprite"]), f"{iid} sprite missing"


def test_suppliers_sell_real_ingredients():
    ings = content.ingredients()
    for sid, s in content.suppliers().items():
        assert _exists(s["sprite"]), f"{sid} sprite missing"
        for ing in s["sells"]:
            assert ing in ings, f"supplier {sid} sells unknown ingredient {ing}"


def test_trucks_reference_valid_unlocks_and_sprites():
    trucks = content.trucks()
    for tid, t in trucks.items():
        assert _exists(t["sprite"]), f"{tid} sprite missing"
        assert t["unlocks_from"] is None or t["unlocks_from"] in trucks


def test_customers_have_sprites():
    for cid, c in content.customers().items():
        assert _exists(c["sprite"]), f"{cid} sprite missing"


def test_locations_reference_real_crowd_suppliers_and_tiles():
    customers = content.customers()
    suppliers = content.suppliers()
    for lid, loc in content.locations().items():
        assert _exists(loc["tile"]), f"{lid} tile missing"
        assert loc["crowd"], f"{lid} has no crowd"
        for arch in loc["crowd"]:
            assert arch in customers, f"{lid} crowd has unknown customer {arch}"
        for sid in loc["nearby_suppliers"]:
            assert sid in suppliers, f"{lid} references unknown supplier {sid}"


def test_levels_reference_real_trucks_suppliers_and_customers():
    trucks, suppliers, customers = content.trucks(), content.suppliers(), content.customers()
    for n in (1, 2, 3):
        d = content.day(n)
        assert d["truck"] in trucks
        assert _exists(d["location_tile"])
        for sid in d["unlocked_suppliers"]:
            assert sid in suppliers
        for spawn in d["customer_spawns"]:
            assert spawn["customer"] in customers


def test_every_truck_cuisine_can_make_something():
    for tid, t in content.trucks().items():
        assert content.recipes_for_cuisine(t["cuisine"]), f"{tid} cuisine makes no recipes"


# --- traffic map (the NYC street graph the pedestrian sim walks) ---
def test_traffic_map_loads_and_edges_reference_real_nodes():
    tm = content.traffic_map()
    nodes = tm["nodes"]
    seen = set()
    for e in tm["edges"]:
        assert e["a"] in nodes and e["b"] in nodes, f"edge refs unknown node {e}"
        assert e["a"] != e["b"], f"self-loop {e}"
        key = frozenset((e["a"], e["b"]))
        assert key not in seen, f"duplicate edge {e}"
        seen.add(key)


def test_traffic_anchors_cover_locations_and_sit_on_map_pos():
    tm = content.traffic_map()
    anchors = tm["location_anchors"]
    assert set(anchors) == set(content.locations())
    for lid, loc in content.locations().items():
        node = tm["nodes"][anchors[lid]]
        assert list(node["pos"]) == list(loc["map_pos"]), f"{lid} anchor off map_pos"


def test_traffic_nodes_in_bounds_and_typed():
    tm = content.traffic_map()
    profiles = tm["profiles"]
    ww, wh = tm["meta"]["world_w"], tm["meta"]["world_h"]
    for nid, rec in tm["nodes"].items():
        x, y = rec["pos"]
        assert 0 <= x <= ww and 0 <= y <= wh, f"{nid} out of world bounds"
        kind = rec["kind"]
        if kind == "zone":
            assert rec["zone"] in profiles, f"{nid} unknown zone"
        elif kind == "subway":
            assert "riders_per_train" in rec and "headway_min" in rec
        elif kind == "bus":
            assert "riders_per_bus" in rec and "headway_min" in rec
        elif kind == "gate":
            assert "walkons_per_hour" in rec
    for prof in profiles.values():
        assert set(prof) >= {"morning", "midday", "afternoon", "evening"}


def test_traffic_map_meta_points_at_a_real_map_image():
    meta = content.traffic_map()["meta"]
    assert meta["world_w"] > 0 and meta["world_h"] > 0
    assert _exists(meta["map_image"]), "map image asset missing"


def test_traffic_edges_follow_streets_not_straight_chords():
    """Most edges must carry `via` waypoints from the road-following router —
    straight chords cut across blocks and dots would ignore the street grid."""
    edges = content.traffic_map()["edges"]
    with_via = sum(1 for e in edges if e.get("via"))
    assert with_via / len(edges) > 0.6, f"only {with_via}/{len(edges)} street-routed"


def test_boroughs_are_connected_by_bridges():
    """Brooklyn must be walkable from Manhattan — i.e. the bridges are wired up."""
    tm = content.traffic_map()
    adj = {n: set() for n in tm["nodes"]}
    for e in tm["edges"]:
        adj[e["a"]].add(e["b"])
        adj[e["b"]].add(e["a"])
    anchors = tm["location_anchors"]
    start = anchors["midtown_plaza"]
    seen, stack = {start}, [start]
    while stack:
        n = stack.pop()
        for m in adj[n]:
            if m not in seen:
                seen.add(m)
                stack.append(m)
    for lid, anchor in anchors.items():
        assert anchor in seen, f"{lid} unreachable from Midtown"
