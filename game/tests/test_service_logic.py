"""Headless tests for pure service math (inventory, spoilage, sale totals)."""

import random

import service_logic as sl
from state import StockLot

BURGER = {"sell_price": 6.5, "ingredients": {"bun": 1, "patty": 1, "lettuce": 1, "tomato": 1}}


def _stocked():
    inv = {}
    for ing in ("bun", "patty", "lettuce", "tomato"):
        sl.add_stock(inv, ing, 3, shelf_life_days=5)
    return inv


def test_can_assemble_true_when_all_ingredients_present():
    assert sl.can_assemble(BURGER, _stocked()) is True


def test_can_assemble_false_when_short_one_ingredient():
    inv = _stocked()
    inv["patty"] = []  # out of patties
    assert sl.can_assemble(BURGER, inv) is False


def test_deduct_removes_exact_quantities_and_prunes_empty_lots():
    inv = _stocked()
    assert sl.deduct_ingredients(BURGER, inv) is True
    assert sl.inv_qty(inv, "bun") == 2
    assert sl.inv_qty(inv, "patty") == 2


def test_deduct_fails_and_is_noop_when_insufficient():
    inv = _stocked()
    inv["bun"] = []
    assert sl.deduct_ingredients(BURGER, inv) is False
    assert sl.inv_qty(inv, "patty") == 3  # nothing spent on a failed assemble


def test_deduct_spends_soonest_to_spoil_lot_first():
    inv = {}
    sl.add_stock(inv, "patty", 1, shelf_life_days=6)  # fresher
    sl.add_stock(inv, "patty", 1, shelf_life_days=2)  # about to spoil
    recipe = {"sell_price": 1, "ingredients": {"patty": 1}}
    sl.deduct_ingredients(recipe, inv)
    remaining = inv["patty"]
    assert len(remaining) == 1 and remaining[0].days_left == 6  # spent the stale one


def test_advance_spoilage_drops_expired_lots_and_reports_quantity():
    inv = {}
    sl.add_stock(inv, "lettuce", 4, shelf_life_days=1)
    sl.add_stock(inv, "bun", 2, shelf_life_days=5)
    spoiled = sl.advance_spoilage(inv, days=1)
    assert spoiled == 4
    assert sl.inv_qty(inv, "lettuce") == 0
    assert sl.inv_qty(inv, "bun") == 2
    assert inv["bun"][0].days_left == 4


def test_sale_total_adds_tip_on_top_of_base():
    money = sl.sale_total(BURGER, customer_tip_rate=0.2)
    assert money["base"] == 6.5
    assert money["tip"] == 1.3
    assert money["total"] == 7.8


def test_sale_total_honors_a_haggled_price():
    money = sl.sale_total(BURGER, customer_tip_rate=0.0, agreed_price=5.0)
    assert money["base"] == 5.0 and money["total"] == 5.0


def test_build_spawn_schedule_at_demand_one_keeps_base_count():
    location = {"crowd": {"customer_student": 1}, "demand_multiplier": 1.0}
    base = [{"t": 10, "customer": "customer_student"}] * 20
    sched = sl.build_spawn_schedule(base, location, rng=random.Random(3))
    assert len(sched) == 20


def test_build_spawn_schedule_scales_up_with_high_demand():
    location = {"crowd": {"customer_student": 1}, "demand_multiplier": 1.25}
    base = [{"t": 10, "customer": "customer_student"}] * 20
    sched = sl.build_spawn_schedule(base, location, rng=random.Random(1))
    assert len(sched) == 25


def test_build_spawn_schedule_scales_down_with_low_demand():
    location = {"crowd": {"customer_student": 1}, "demand_multiplier": 0.8}
    base = [{"t": i * 10, "customer": "customer_student"} for i in range(20)]
    sched = sl.build_spawn_schedule(base, location, rng=random.Random(2))
    assert 10 <= len(sched) <= 17


def test_build_spawn_schedule_rival_cuts_into_demand():
    location = {
        "crowd": {"customer_student": 1},
        "demand_multiplier": 1.0,
        "rival_contested": True,
    }
    base = [{"t": 10, "customer": "customer_student"}] * 20
    sched = sl.build_spawn_schedule(base, location, rng=random.Random(4))
    assert 10 <= len(sched) <= 17
