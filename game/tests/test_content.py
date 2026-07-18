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
    assert content.customers() and content.suppliers() and content.neighborhoods()
    assert content.traffic_events()["templates"]
    assert content.num_days() == 7
    for n in range(1, content.num_days() + 1):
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


def test_neighborhoods_are_well_formed():
    customers = content.customers()
    for hid, h in content.neighborhoods().items():
        assert h["name"] and h["blurb"], f"{hid} missing name/blurb"
        assert h["rent"] > 0, f"{hid} needs a rent"
        assert len(h["center"]) == 2 and h["radius"] > 0
        assert len(h["tint"]) == 3
        assert h["crowd"], f"{hid} has no crowd"
        for arch in h["crowd"]:
            assert arch in customers, f"{hid} crowd has unknown customer {arch}"


def test_levels_reference_real_trucks_suppliers_and_service_tuning():
    trucks, suppliers = content.trucks(), content.suppliers()
    for n in range(1, content.num_days() + 1):
        d = content.day(n)
        assert d["truck"] in trucks
        assert _exists(d["location_tile"])
        for sid in d["unlocked_suppliers"]:
            assert sid in suppliers
        assert d["walkups_per_hour"] > 0
        assert "shift_length_s" not in d and "customer_spawns" not in d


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


def test_every_neighborhood_has_parkable_streets():
    """A district with no streets in it could never be parked in."""
    import traffic
    traffic.reset_caches()
    g = traffic.load_graph()
    empty = [h for h, eids in g.hood_edges.items() if not eids]
    assert not empty, f"districts with no streets: {empty}"


def test_traffic_nodes_in_bounds_and_typed():
    tm = content.traffic_map()
    zone_types = content.traffic_profiles()["zone_type_multiplier"]
    ww, wh = tm["meta"]["world_w"], tm["meta"]["world_h"]
    for nid, rec in tm["nodes"].items():
        x, y = rec["pos"]
        assert 0 <= x <= ww and 0 <= y <= wh, f"{nid} out of world bounds"
        kind = rec["kind"]
        if kind == "zone":
            assert rec["zone"] in zone_types, f"{nid} unknown zone"
        elif kind == "subway":
            assert "riders_per_train" in rec and "headway_min" in rec
        elif kind == "bus":
            assert "riders_per_bus" in rec and "headway_min" in rec
        elif kind == "gate":
            assert "walkons_per_hour" in rec
def test_weekly_traffic_profiles_are_complete():
    raw = content.traffic_profiles()
    assert set(raw["day_groups"]) == {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
    assert set(raw["weekday_adjustments"]) == set(raw["day_groups"])
    expected_adjustments = {"transit", *raw["activity_profiles"]}
    for adjustments in raw["weekday_adjustments"].values():
        assert set(adjustments) == expected_adjustments
        assert all(v > 0 for v in adjustments.values())
    for curve in raw["transit"].values():
        assert len(curve) == 24 and all(v >= 0 for v in curve)
    for profile in raw["activity_profiles"].values():
        assert set(profile) == {"weekday", "friday", "saturday", "sunday"}
        assert all(len(curve) == 24 for curve in profile.values())
    for hood in content.neighborhoods().values():
        assert hood["activity_profile"] in raw["activity_profiles"]
        assert hood["activity_scale"] > 0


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


def test_traffic_event_templates_reference_real_targets():
    nodes = content.traffic_map()["nodes"]
    valid_days = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
    for tid, template in content.traffic_events()["templates"].items():
        assert template["type"] in {"zone_surge", "station_disruption"}
        assert set(template["weekdays"]) <= valid_days
        assert template["duration_min"][0] <= template["duration_min"][1]
        assert all(0 <= lo <= hi < 1440 for lo, hi in template["time_windows"])
        for node in template.get("targets", []):
            assert node in nodes, f"{tid} references unknown target {node}"


def test_brooklyn_graph_covers_major_visible_corridors():
    """Regression guard for the Brooklyn infill, not a claim of GIS precision."""
    import traffic
    traffic.reset_caches()
    graph = traffic.load_graph()
    required = {
        "x_bk_williamsburg", "x_bk_dumbo", "x_bk_flatbush_n",
        "x_bk_bedford", "x_bk_prospect_w", "x_bk_prospect_s",
        "x_bk_prospect_e", "x_bk_redhook", "z_arena_bk", "z_prospect_park",
    }
    assert required <= set(graph.node_ids)
    # These map points sit on the visible Prospect Park and Red Hook corridors.
    for point in ((863, 693), (915, 725), (979, 693), (650, 720)):
        _, edge, distance = traffic.snap_to_street(graph, point)
        assert edge is not None and distance <= 8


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
