"""Headless tests for the kitchen gather-then-cook pure helpers (service_logic)."""

import service_logic as sl

BURGER = {"sell_price": 6.5, "prep_time_s": 30,
          "ingredients": {"bun": 1, "patty": 1, "lettuce": 1, "tomato": 1}}
FRIES = {"sell_price": 3.0, "prep_time_s": 25, "ingredients": {"potato": 2}}
RECIPES = {"burger": BURGER, "fries": FRIES}

# ingredient id -> category, as content.ingredients() would supply it
CATEGORY_OF = {
    "bun": "bakery", "patty": "meat", "lettuce": "produce",
    "tomato": "produce", "potato": "produce",
}


def _stocked(*ings, qty=3):
    inv = {}
    for ing in ings:
        sl.add_stock(inv, ing, qty, shelf_life_days=5)
    return inv


# ---- max_batch_assemble ----
def test_max_batch_assemble_caps_at_inventory():
    inv = _stocked("bun", "patty", "lettuce", "tomato", qty=2)  # only 2 full burgers in stock
    assert sl.max_batch_assemble(BURGER, inv, cap=5) == 2


def test_max_batch_assemble_caps_at_requested_cap():
    inv = _stocked("bun", "patty", "lettuce", "tomato", qty=10)
    assert sl.max_batch_assemble(BURGER, inv, cap=3) == 3


def test_max_batch_assemble_zero_when_any_ingredient_short():
    inv = _stocked("bun", "patty", "lettuce", "tomato", qty=2)
    inv["patty"] = []
    assert sl.max_batch_assemble(BURGER, inv, cap=5) == 0


# ---- choose_batch ----
def test_choose_batch_returns_first_fillable_order_as_batch_of_one():
    inv = _stocked("bun", "patty", "lettuce", "tomato")
    assert sl.choose_batch(["burger"], [], inv, RECIPES, max_batch=3) == ("burger", 1)


def test_choose_batch_groups_repeated_orders_for_the_same_recipe():
    inv = _stocked("bun", "patty", "lettuce", "tomato", qty=10)
    # three customers all want a burger: batch them into one cook
    assert sl.choose_batch(["burger", "burger", "burger"], [], inv, RECIPES, max_batch=3) == (
        "burger",
        3,
    )


def test_choose_batch_caps_batch_size_even_with_more_orders_and_stock():
    inv = _stocked("bun", "patty", "lettuce", "tomato", qty=10)
    orders = ["burger"] * 5
    assert sl.choose_batch(orders, [], inv, RECIPES, max_batch=3) == ("burger", 3)


def test_choose_batch_shrinks_batch_to_what_inventory_can_cover():
    inv = _stocked("bun", "patty", "lettuce", "tomato", qty=2)  # only 2 burgers worth
    assert sl.choose_batch(["burger", "burger", "burger"], [], inv, RECIPES, max_batch=3) == (
        "burger",
        2,
    )


def test_choose_batch_skips_orders_already_in_progress():
    inv = _stocked("bun", "patty", "lettuce", "tomato", "potato")
    # burger is already being made; fries is the next fillable order
    assert sl.choose_batch(["burger", "fries"], ["burger"], inv, RECIPES, max_batch=3) == (
        "fries",
        1,
    )


def test_choose_batch_skips_out_of_stock_orders():
    inv = _stocked("potato")  # enough for fries, but no burger ingredients
    assert sl.choose_batch(["burger", "fries"], [], inv, RECIPES, max_batch=3) == ("fries", 1)


def test_choose_batch_returns_none_when_nothing_fillable():
    inv = _stocked("potato")
    inv["potato"] = []  # now not even fries can be made
    assert sl.choose_batch(["burger", "fries"], [], inv, RECIPES, max_batch=3) is None


# ---- station_ingredients ----
def test_station_ingredients_returns_only_this_stations_categories():
    produce = sl.STATION_CATEGORIES["produce"]
    assert sorted(sl.station_ingredients(BURGER, set(), produce, CATEGORY_OF)) == ["lettuce", "tomato"]

    fridge = sl.STATION_CATEGORIES["fridge"]  # meat/dairy/beverage
    assert sl.station_ingredients(BURGER, set(), fridge, CATEGORY_OF) == ["patty"]


def test_station_ingredients_excludes_already_gathered():
    produce = sl.STATION_CATEGORIES["produce"]
    assert sl.station_ingredients(BURGER, {"lettuce"}, produce, CATEGORY_OF) == ["tomato"]


def test_station_ingredients_empty_when_station_offers_nothing_new():
    fridge = sl.STATION_CATEGORIES["fridge"]
    assert sl.station_ingredients(BURGER, {"patty"}, fridge, CATEGORY_OF) == []


# ---- is_fully_gathered ----
def test_is_fully_gathered_false_until_all_present():
    assert sl.is_fully_gathered(BURGER, set()) is False
    assert sl.is_fully_gathered(BURGER, {"bun", "patty", "lettuce"}) is False


def test_is_fully_gathered_true_when_every_ingredient_gathered():
    assert sl.is_fully_gathered(BURGER, {"bun", "patty", "lettuce", "tomato"}) is True


# ---- deduct_one (FEFO spend of a single ingredient) ----
def test_deduct_one_spends_soonest_to_spoil_lot_first():
    inv = {}
    sl.add_stock(inv, "patty", 1, shelf_life_days=6)  # fresher
    sl.add_stock(inv, "patty", 1, shelf_life_days=2)  # about to spoil
    assert sl.deduct_one(inv, "patty", 1) is True
    remaining = inv["patty"]
    assert len(remaining) == 1 and remaining[0].days_left == 6  # spent the stale one


def test_deduct_one_refuses_and_is_noop_when_short():
    inv = _stocked("patty", qty=1)
    assert sl.deduct_one(inv, "patty", 2) is False
    assert sl.inv_qty(inv, "patty") == 1  # nothing spent on a failed deduct


def test_deduct_one_spans_multiple_lots_fefo():
    inv = {}
    sl.add_stock(inv, "bun", 2, shelf_life_days=3)  # stale lot spent first
    sl.add_stock(inv, "bun", 2, shelf_life_days=9)
    assert sl.deduct_one(inv, "bun", 3) is True
    assert sl.inv_qty(inv, "bun") == 1
    assert inv["bun"][0].days_left == 9  # the fresher lot's remainder survives
