"""Pure gameplay math for the service phase — no pygame, no scene state.

Operates on a plain inventory dict (``ingredient -> list[StockLot]``) so it can
be unit-tested headless by hand-building lots, exactly like test_systems.py.
Lots of the same ingredient age independently; consumption spends the
soonest-to-spoil lot first (FEFO) to minimise waste.
"""

from state import StockLot

# Kitchen-side mapping: the 7 ingredient categories fold into 3 gather stations.
# Drives which ingredient-station stocks which ingredients (kitchen only — has no
# bearing on which supplier sells what). Kept as data next to the pure helpers.
STATION_CATEGORIES = {
    "fridge": ("meat", "dairy", "beverage"),   # cold-chain
    "pantry": ("bakery", "pantry", "packaging"),  # dry goods
    "produce": ("produce",),
}


def inv_qty(inventory: dict, ingredient: str) -> int:
    return sum(lot.qty for lot in inventory.get(ingredient, []))


def can_assemble(recipe: dict, inventory: dict) -> bool:
    return all(inv_qty(inventory, ing) >= need for ing, need in recipe["ingredients"].items())


def deduct_one(inventory: dict, ingredient: str, qty: int) -> bool:
    """Spend `qty` of a single ingredient (FEFO — soonest-to-spoil lot first).
    Returns False and changes nothing if there isn't enough."""
    if inv_qty(inventory, ingredient) < qty:
        return False
    lots = sorted(inventory.get(ingredient, []), key=lambda l: l.days_left)
    need = qty
    for lot in lots:
        if need <= 0:
            break
        take = min(lot.qty, need)
        lot.qty -= take
        need -= take
    inventory[ingredient] = [l for l in lots if l.qty > 0]
    return True


def deduct_ingredients(recipe: dict, inventory: dict) -> bool:
    """Spend a recipe's ingredients (FEFO). Returns False and changes nothing if
    the inventory can't cover it."""
    if not can_assemble(recipe, inventory):
        return False
    for ing, need in recipe["ingredients"].items():
        deduct_one(inventory, ing, need)
    return True


# ---- kitchen gather-then-cook helpers (drive ServiceScene, tested headless) ----
def max_batch_assemble(recipe: dict, inventory: dict, cap: int) -> int:
    """How many portions of `recipe` the inventory can currently assemble,
    capped at `cap`. 0 if even one portion can't be covered."""
    n = cap
    for ing, need in recipe["ingredients"].items():
        n = min(n, inv_qty(inventory, ing) // need)
    return max(0, n)


def choose_batch(
    ordered_recipe_ids: list, in_progress: list, inventory: dict, recipes: dict, max_batch: int
) -> tuple | None:
    """Pick a recipe to gather for, batching every open order for that same
    recipe (every taken-but-unfulfilled order counted in `ordered_recipe_ids`)
    into one cook — up to `max_batch` and however many the inventory can
    actually cover. Skips a recipe already being gathered/cooked elsewhere.
    Returns (recipe_id, batch_qty), or None if nothing is fillable."""
    seen = set()
    for rid in ordered_recipe_ids:
        if rid in in_progress or rid in seen:
            continue
        seen.add(rid)
        wanted = min(ordered_recipe_ids.count(rid), max_batch)
        qty = max_batch_assemble(recipes[rid], inventory, wanted)
        if qty > 0:
            return rid, qty
    return None


def station_ingredients(
    recipe: dict, gathered: set, station_categories: tuple, category_of: dict
) -> list:
    """The recipe's not-yet-gathered ingredients this station stocks (i.e. whose
    category is one of the station's categories). `category_of` maps ingredient
    id -> category (from content.ingredients())."""
    return [
        ing
        for ing in recipe["ingredients"]
        if ing not in gathered and category_of[ing] in station_categories
    ]


def is_fully_gathered(recipe: dict, gathered: set) -> bool:
    """True once every ingredient the recipe needs has been picked up."""
    return all(ing in gathered for ing in recipe["ingredients"])


def add_stock(inventory: dict, ingredient: str, qty: int, shelf_life_days: int) -> None:
    """Add a fresh lot (a supplier delivery, or M1 pre-stocking)."""
    inventory.setdefault(ingredient, []).append(
        StockLot(ingredient=ingredient, qty=qty, days_left=shelf_life_days)
    )


def land_deliveries(inventory: dict, pending: list) -> list:
    """Advance in-transit supplier orders by one day; land any that arrive as fresh
    stock. Returns the still-in-transit deliveries."""
    remaining = []
    for d in pending:
        d.days_left -= 1
        if d.days_left <= 0:
            add_stock(inventory, d.ingredient, d.qty, d.shelf_life_days)
        else:
            remaining.append(d)
    return remaining


def advance_spoilage(inventory: dict, days: int = 1) -> int:
    """Age every lot by `days`; drop what spoils. Returns the spoiled quantity."""
    spoiled = 0
    for ing, lots in list(inventory.items()):
        kept = []
        for lot in lots:
            lot.days_left -= days
            if lot.days_left <= 0:
                spoiled += lot.qty
            else:
                kept.append(lot)
        inventory[ing] = kept
    return spoiled


def build_spawn_schedule(flow_profile: list, location: dict, rng,
                         duration_min: int, shift_seconds: float,
                         walkups_per_hour: float) -> list:
    """Convert the selected curb's quarter-hour pedestrian flow into walk-ups.

    ``flow_profile`` contains ratios against a representative NYC curb. The
    level's conversion rate controls game balance; traffic controls when and how
    many opportunities occur. Pure and deterministic given ``rng``.
    """
    crowd = location.get("crowd") or {}
    archetypes = list(crowd.keys())
    weights = list(crowd.values())
    contested = 0.72 if location.get("rival_contested") else 1.0

    def pick():
        return rng.choices(archetypes, weights)[0] if archetypes else "customer_student"

    out = []
    for sample in flow_profile:
        # One sample is fifteen game minutes. Cap extremes so one graph anomaly
        # cannot create an impossible queue.
        ratio = max(0.15, min(2.5, sample.get("ratio", 0.0)))
        expected = walkups_per_hour * 0.25 * ratio * contested
        count = int(expected)
        if rng.random() < expected - count:
            count += 1
        for _ in range(count):
            game_min = min(
                duration_min,
                sample["offset_min"] + rng.uniform(0.0, 15.0),
            )
            t = game_min / max(1, duration_min) * shift_seconds
            out.append({"t": min(max(0.5, t), max(0.5, shift_seconds - 0.5)),
                        "customer": pick()})
    out.sort(key=lambda s: s["t"])
    return out


def sale_total(recipe: dict, customer_tip_rate: float, agreed_price: float | None = None) -> dict:
    """Money from one sale. agreed_price overrides the list price (customer haggle
    in M4); tip is a fraction of what's actually paid."""
    base = recipe["sell_price"] if agreed_price is None else agreed_price
    tip = round(base * customer_tip_rate, 2)
    return {"base": round(base, 2), "tip": tip, "total": round(base + tip, 2)}
