"""Headless tests for the pedestrian traffic simulation (game/traffic.py).

Pure functions over the real content graph + hand-built RunStates. No display.
"""

import random

import content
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
    assert set(g.location_edges) == set(content.locations())


def test_validate_graph_flags_bad_edge_and_anchor():
    raw = {
        "profiles": {"office": {"morning": 1, "midday": 1, "afternoon": 1, "evening": 1}},
        "nodes": {"n0": {"pos": [200, 200], "kind": "intersection"}},
        "edges": [{"a": "n0", "b": "ghost"}],
        "location_anchors": {"midtown_plaza": "n0"},
    }
    locs = {"midtown_plaza": {"map_pos": [250, 170]}}
    problems = traffic.validate_graph(raw, locs)
    assert any("ghost" in p for p in problems)
    assert any("anchor" in p.lower() or "map_pos" in p for p in problems)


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
    assert d1.location_foot == d2.location_foot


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
    # office-heavy Midtown quiets down at lunch on the weekend...
    assert mon.location_foot["midtown_plaza"]["window"] > \
        sat.location_foot["midtown_plaza"]["window"]
    # ...while residential Brooklyn's midday foot traffic rises
    assert sat.location_foot["brooklyn_corner"]["window"] > \
        mon.location_foot["brooklyn_corner"]["window"]


def test_lunch_window_is_a_local_peak_for_food_spot():
    g, routes = _graph_routes()
    dt = traffic.simulate_day(g, routes, 1, 1234, weather="sunny")
    bb = dt.location_foot["union_market"]["by_bucket"]
    lunch_peak = max(bb[traffic.LUNCH_START:traffic.LUNCH_END])
    lull = bb[34]  # mid-afternoon
    assert lunch_peak > lull, "lunch window should out-draw the afternoon lull"
    assert dt.location_foot["union_market"]["window"] > 0


def test_rain_reduces_park_traffic():
    g, routes = _graph_routes()
    sunny = traffic.simulate_day(g, routes, 1, 1234, weather="sunny", events=[])
    rain = traffic.simulate_day(g, routes, 1, 1234, weather="rain", events=[])
    assert rain.location_foot["park_entrance"]["total"] < \
        sunny.location_foot["park_entrance"]["total"]


def test_station_closure_starves_nearby_flow():
    g, routes = _graph_routes()
    base = traffic.simulate_day(g, routes, 1, 1234, weather="sunny", events=[])
    closed = traffic.simulate_day(g, routes, 1, 1234, weather="sunny",
                                  events=[{"type": "station_closure",
                                           "node": "sub_atlantic", "label": "x"}])
    assert closed.location_foot["brooklyn_corner"]["total"] < \
        base.location_foot["brooklyn_corner"]["total"]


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


def test_effective_demand_bounded_monotone_and_empty_safe():
    locs = content.locations()
    # empty history -> exactly the static value
    for lid, loc in locs.items():
        assert traffic.effective_demand_multiplier({}, locs, lid, 1) == \
            loc["demand_multiplier"]

    run = RunState(day=3, seed=1234)
    traffic.reset_caches()
    traffic.ensure_history(run)
    effs = {lid: traffic.effective_demand_multiplier(run.traffic_history, locs, lid, 3)
            for lid in locs}
    for e in effs.values():
        assert traffic.DEMAND_LO <= e <= traffic.DEMAND_HI
    # the busiest spot should out-rank the quietest
    busy = max(run.traffic_history[3].location_foot,
               key=lambda l: run.traffic_history[3].location_foot[l]["window"])
    quiet = min(run.traffic_history[3].location_foot,
                key=lambda l: run.traffic_history[3].location_foot[l]["window"])
    assert effs[busy] > effs[quiet]


def test_apply_demand_does_not_mutate_content():
    run = RunState(day=2, seed=1234, location_id="midtown_plaza")
    traffic.reset_caches()
    traffic.ensure_history(run)
    loc = content.locations()["midtown_plaza"]
    before = loc["demand_multiplier"]
    out = traffic.apply_demand(loc, run)
    assert content.locations()["midtown_plaza"]["demand_multiplier"] == before
    assert out is not loc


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
    assert traffic.bucket_label(0) == "07:00"
    assert traffic.bucket_label(16) == "11:00"
    assert traffic.weekday_label(1) == "Mon"
    assert traffic.weekday_label(6) == "Sat"
