"""Headless tests for the pedestrian traffic simulation (game/traffic.py).

Pure functions over the real content graph + hand-built RunStates. No display.
"""

import math
import random

import content
import hoods
import traffic
from state import RunState


def _graph_routes(seed=1234):
    traffic.reset_caches()
    g = traffic.load_graph()
    return g, traffic.route_table(g, seed)


def test_graph_loads_and_is_connected():
    traffic.reset_caches()
    g = traffic.load_graph()
    seen, stack = {0}, [0]
    while stack:
        u = stack.pop()
        for v, _ in g.adj[u]:
            if v not in seen:
                seen.add(v)
                stack.append(v)
    assert len(seen) == len(g.node_ids), "graph must be fully connected"
    assert g.sources and g.zones
    assert set(g.hood_edges) == set(content.neighborhoods())


def test_graph_edges_do_not_take_block_loops():
    """Stored edge geometry must not visually read as a second street network."""
    traffic.reset_caches()
    g = traffic.load_graph()
    over = []
    for ei, line in enumerate(g.polylines):
        chord = math.dist(line[0], line[-1])
        length = sum(math.dist(a, b) for a, b in zip(line, line[1:]))
        ratio = length / chord if chord else 1.0
        if ratio > 2.2:
            a, b = (g.node_ids[i] for i in g.edges[ei])
            over.append(f"{a}<->{b} ({ratio:.2f}x)")
    assert not over, f"over-detoured graph edges: {', '.join(over)}"


def test_validate_graph_flags_bad_edge_and_zone():
    raw = {
        "meta": {"world_w": 1400, "world_h": 764},
        "profiles": {"office": {"morning": 1, "midday": 1, "afternoon": 1, "evening": 1}},
        "nodes": {"n0": {"pos": [200, 200], "kind": "intersection"},
                  "n1": {"pos": [9999, 9999], "kind": "zone", "zone": "nope"}},
        "edges": [{"a": "n0", "b": "ghost"}],
    }
    problems = traffic.validate_graph(raw)
    assert any("ghost" in p for p in problems)
    assert any("outside world" in p for p in problems)
    assert any("unknown profile" in p for p in problems)


def test_route_variants_deterministic_and_distinct():
    g, _ = _graph_routes()
    a = traffic.route_table(g, 1234)
    b = traffic.route_table(g, 1234)
    assert a is b  # cached
    # at least some origin/destination pairs should route differently per variant
    def distinct(o, d):
        paths = [a["paths"].get((o, d, v)) for v in range(traffic.K_VARIANTS)]
        return any(paths[0] != p for p in paths[1:])

    assert any(distinct(o, d) for o in g.sources for d in g.zones), \
        "jittered variants should produce alternate routes for some pairs"


def test_simulate_day_deterministic_given_seed():
    g, routes = _graph_routes()
    d1 = traffic.simulate_day(g, routes, 1, 1234)
    d2 = traffic.simulate_day(g, routes, 1, 1234)
    assert d1.flows == d2.flows
    assert d1.hood_foot == d2.hood_foot


def test_different_days_differ():
    g, routes = _graph_routes()
    d3 = traffic.simulate_day(g, routes, 3, 1234)
    d4 = traffic.simulate_day(g, routes, 4, 1234)
    assert d3.flows != d4.flows


def test_flow_spreads_not_all_on_one_edge():
    g, routes = _graph_routes()
    dt = traffic.simulate_day(g, routes, 1, 1234)
    per_edge = [sum(dt.flows[b][ei][0] + dt.flows[b][ei][1] for b in range(traffic.NUM_BUCKETS))
                for ei in range(len(g.edges))]
    total = sum(per_edge)
    assert total > 0
    assert max(per_edge) / total < 0.25, "route choice should spread flow"


def test_weekend_shifts_office_down_residential_up():
    g, routes = _graph_routes()
    mon = traffic.simulate_day(g, routes, 1, 1234, weather="sunny")   # weekday
    sat = traffic.simulate_day(g, routes, 6, 1234, weather="sunny")   # weekend
    # office-heavy Midtown quiets down at lunch on the weekend, more than a
    # residential district does
    assert mon.hood_foot["midtown"]["window"] > sat.hood_foot["midtown"]["window"]
    mid_keep = sat.hood_foot["midtown"]["window"] / mon.hood_foot["midtown"]["window"]
    res_keep = (sat.hood_foot["brooklyn"]["window"]
                / max(1.0, mon.hood_foot["brooklyn"]["window"]))
    assert res_keep > mid_keep


def test_lunch_window_is_a_local_peak_for_food_district():
    g, routes = _graph_routes()
    dt = traffic.simulate_day(g, routes, 1, 1234, weather="sunny")
    bb = dt.hood_foot["union_sq"]["by_bucket"]
    lunch_peak = max(bb[traffic.LUNCH_START:traffic.LUNCH_END])
    lull = bb[34]  # mid-afternoon
    assert lunch_peak > lull, "lunch window should out-draw the afternoon lull"
    assert dt.hood_foot["union_sq"]["window"] > 0


def test_rain_reduces_park_traffic():
    g, routes = _graph_routes()
    sunny = traffic.simulate_day(g, routes, 1, 1234, weather="sunny", events=[])
    rain = traffic.simulate_day(g, routes, 1, 1234, weather="rain", events=[])
    assert rain.hood_foot["central_park"]["total"] < \
        sunny.hood_foot["central_park"]["total"]


def test_station_closure_starves_nearby_flow():
    g, routes = _graph_routes()
    base = traffic.simulate_day(g, routes, 1, 1234, weather="sunny", events=[])
    closed = traffic.simulate_day(g, routes, 1, 1234, weather="sunny",
                                  events=[{"type": "station_closure",
                                           "node": "sub_atlantic", "label": "x"}])
    assert closed.hood_foot["brooklyn"]["total"] < base.hood_foot["brooklyn"]["total"]


def test_ensure_history_fills_only_up_to_today_and_prunes():
    traffic.reset_caches()
    run = RunState(day=1, seed=1234)
    traffic.ensure_history(run)
    assert set(run.traffic_history) == {1}  # organic: no pre-day-1 backfill

    before = run.traffic_history[1].flows
    traffic.ensure_history(run)  # idempotent
    assert run.traffic_history[1].flows is before

    run.day = 12
    traffic.ensure_history(run)
    assert len(run.traffic_history) == traffic.KEEP_DAYS
    assert min(run.traffic_history) == 12 - traffic.KEEP_DAYS + 1
    assert max(run.traffic_history) == 12


def test_spot_stats_bounded_and_busier_curb_beats_quiet_one():
    traffic.reset_caches()
    g = traffic.load_graph()
    run = RunState(day=3, seed=1234)
    traffic.ensure_history(run)
    dt = run.traffic_history[3]

    # rank every intersection by the trade walking past it
    by_foot = sorted(g.pos, key=lambda p: traffic.foot_at(dt, g, p)["window"])
    quiet, busy = by_foot[0], by_foot[-1]
    s_busy = traffic.spot_stats(run.traffic_history, g, busy, 3)
    s_quiet = traffic.spot_stats(run.traffic_history, g, quiet, 3)
    assert s_busy["foot"] > s_quiet["foot"]
    assert s_busy["demand"] > s_quiet["demand"]
    for s in (s_busy, s_quiet):
        assert traffic.DEMAND_LO <= s["demand"] <= traffic.DEMAND_HI
    assert s_busy["contested"] and not s_quiet["contested"]


def test_spot_stats_with_no_history_falls_back_to_district_base():
    traffic.reset_caches()
    g = traffic.load_graph()
    pos = g.pos[0]
    st = traffic.spot_stats({}, g, pos, 1)
    base = hoods.hood_of(pos).get("demand_base", 1.0)
    assert st["demand"] == max(traffic.DEMAND_LO, min(traffic.DEMAND_HI, base))
    assert st["contested"] is False


def test_snap_to_street_lands_on_the_network():
    traffic.reset_caches()
    g = traffic.load_graph()
    # a point pulled off a known street should snap back onto some edge
    target = g.polylines[3][len(g.polylines[3]) // 2]
    p, ei, d = traffic.snap_to_street(g, (target[0] + 25, target[1] + 25))
    assert p is not None and ei is not None
    assert d <= 36
    on_edge, _ = traffic._dist_to_edge(g.polylines[ei], p)
    assert on_edge < 1e-6, "snapped point must lie on its edge"


def test_spot_location_uses_the_district_crowd():
    traffic.reset_caches()
    g = traffic.load_graph()
    run = RunState(day=2, seed=1234)
    traffic.ensure_history(run)
    run.park_pos = traffic.snap_to_street(g, content.neighborhoods()["midtown"]["center"])[0]
    loc = traffic.spot_location(run, g)
    assert loc["name"] == content.neighborhoods()["midtown"]["name"]
    assert loc["crowd"] == content.neighborhoods()["midtown"]["crowd"]
    assert traffic.DEMAND_LO <= loc["demand_multiplier"] <= traffic.DEMAND_HI


def test_sample_edges_biases_to_busy_edges():
    g, routes = _graph_routes()
    dt = traffic.simulate_day(g, routes, 1, 1234)
    # pick the single busiest bucket/edge and confirm sampling favors hot edges
    busiest_b = max(range(traffic.NUM_BUCKETS),
                    key=lambda b: sum(f[0] + f[1] for f in dt.flows[b]))
    rng = random.Random(0)
    picks = traffic.sample_edges(g, dt, busiest_b, 400, rng)
    assert picks
    flow = [dt.flows[busiest_b][ei][0] + dt.flows[busiest_b][ei][1]
            for ei in range(len(g.edges))]
    # never place a walker on a dead street, and heavily favour busy ones
    assert all(flow[ei] > 0 for ei, _ in picks)
    avg_all = sum(flow) / len(flow)
    avg_sampled = sum(flow[ei] for ei, _ in picks) / len(picks)
    assert avg_sampled > 2 * avg_all


def test_bucket_and_weekday_labels():
    assert traffic.NUM_BUCKETS == 96
    assert traffic.bucket_label(0) == "00:00"
    assert traffic.bucket_label(44) == "11:00"
    assert traffic.bucket_label(95) == "23:45"
    assert traffic.weekday_label(1) == "Mon"
    assert traffic.weekday_label(6) == "Sat"
    assert traffic.weekday_name(1) == "Monday"
    assert traffic.weekday_name(7) == "Sunday"


def test_shift_clock_is_proportional_and_rolls_over_midnight():
    assert traffic.real_shift_seconds(600) == 180
    assert traffic.real_shift_seconds(60) == 18
    day, minute = traffic.shift_clock(5, 22 * 60, 6 * 60, 54)
    assert (day, minute) == (6, 60)  # halfway: Saturday 01:00
    refs = traffic.shift_bucket_refs(5, 22 * 60, 6 * 60)
    assert refs[0] == (5, 88)
    assert refs[-1] == (6, 15)


def test_full_day_has_overnight_flow_and_saturday_nightlife_uplift():
    g, routes = _graph_routes()
    mon = traffic.simulate_day(g, routes, 1, 1234, weather="sunny", events=[])
    sat = traffic.simulate_day(g, routes, 6, 1234, weather="sunny", events=[])
    assert mon.hood_foot["lower_east"]["by_bucket"][4] > 0  # 01:00
    assert sat.hood_foot["lower_east"]["by_bucket"][4] > \
        mon.hood_foot["lower_east"]["by_bucket"][4]


def test_selected_window_changes_spot_traffic():
    traffic.reset_caches()
    g = traffic.load_graph()
    run = RunState(day=1, seed=1234)
    traffic.ensure_history(run)
    pos = traffic.snap_to_street(g, content.neighborhoods()["fidi"]["center"])[0]
    lunch = traffic.foot_for_shift(run.traffic_history, g, pos, 1, 11 * 60, 120)
    night = traffic.foot_for_shift(run.traffic_history, g, pos, 1, 2 * 60, 120)
    assert lunch["total"] > night["total"]


def test_shift_reference_is_reused_while_dragging_truck():
    traffic.reset_caches()
    g = traffic.load_graph()
    run = RunState(day=1, seed=1234)
    traffic.ensure_history(run)
    traffic.spot_stats(run.traffic_history, g, g.pos[0], 1, 11 * 60, 600)
    cached = len(traffic._shift_ref_cache)
    traffic.spot_stats(run.traffic_history, g, g.pos[-1], 1, 11 * 60, 600)
    assert cached == 1
    assert len(traffic._shift_ref_cache) == cached


def test_timed_event_is_local_and_expires():
    g, routes = _graph_routes()
    node = "z_arena_bk"
    pos = g.nodes[node]["pos"]
    event = {
        "id": "test-game",
        "type": "zone_surge",
        "node": node,
        "pos": pos,
        "label": "Test game",
        "marker": "boost",
        "effect_profile": "sustained",
        "strength": 3.0,
        "radius": 160,
        "start_abs_min": 11 * 60,
        "end_abs_min": 13 * 60,
    }
    base = traffic.simulate_day(g, routes, 1, 1234, weather="sunny", events=[])
    boosted = traffic.simulate_day(g, routes, 1, 1234, weather="sunny", events=[event])
    base_foot = traffic.foot_at(base, g, pos)["by_bucket"]
    boost_foot = traffic.foot_at(boosted, g, pos)["by_bucket"]
    assert boost_foot[48] > base_foot[48]       # noon, inside the event
    assert boost_foot[32] == base_foot[32]      # 08:00, before it starts
    assert traffic.event_active(event, 1, 11 * 60)
    assert not traffic.event_active(event, 1, 13 * 60)


def test_shift_event_schedule_is_deterministic_and_covers_four_hour_blocks():
    def scheduled():
        traffic.reset_caches()
        run = RunState(day=5, seed=2468, work_start_min=17 * 60,
                       work_duration_min=10 * 60)
        traffic.ensure_shift_history(run)
        return run, traffic.schedule_shift_events(run)

    run1, events1 = scheduled()
    run2, events2 = scheduled()
    assert events1 == events2

    day_start = (run1.day - 1) * 1440
    starts_today = [e for e in events1
                    if day_start <= e["start_abs_min"] < day_start + 1440]
    assert 3 <= len(starts_today) <= 5

    shift_start = day_start + run1.work_start_min
    shift_end = shift_start + run1.work_duration_min
    for block_start in range(shift_start, shift_end, 4 * 60):
        block_end = min(shift_end, block_start + 4 * 60)
        assert any(e["start_abs_min"] < block_end
                   and e["end_abs_min"] > block_start for e in events1)

    # A Friday evening schedule must expose eventful flow to service gameplay
    # and retain any event that carries into Saturday.
    assert run1.traffic_history[5].events
    assert 6 in run1.traffic_history


def test_overnight_event_query_uses_absolute_campaign_time():
    event = {
        "id": "overnight",
        "type": "zone_surge",
        "node": "x_les",
        "label": "Nightlife",
        "start_abs_min": 5 * 1440 - 60,  # Friday 23:00
        "end_abs_min": 5 * 1440 + 120,   # Saturday 02:00
    }
    assert traffic.event_active(event, 5, 23 * 60 + 30)
    assert traffic.event_active(event, 6, 60)
    assert not traffic.event_active(event, 6, 2 * 60)
