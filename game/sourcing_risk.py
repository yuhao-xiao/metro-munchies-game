"""Pure hidden-quality + seasonal-mismatch logic for the supply negotiation.

Ingredients carry a `seasonal` tag in content/ingredients.json (a season name,
or false for year-round goods); levels carry a `season` in
content/levels/day_NN.json. Buying something out of its season is the
player-visible social cue (season_hint) that should make them probe the
supplier before committing — but the actual condition of *this* lot is a
hidden roll (hidden_quality), deterministic from (ingredient, supplier, day,
run seed) so it's reproducible and testable, and never shown to the player
directly. It only surfaces as a shortened shelf life once bought
(quality_shelf_multiplier) — the "should've asked" consequence for skipping
the probe. Off-season stock and less-reliable suppliers both bias the roll
lower; either can still turn out fine, it's a risk signal, not a verdict.
"""

import hashlib


def is_off_season(ingredient: dict, level_season: str | None) -> bool:
    tag = ingredient.get("seasonal")
    return bool(tag) and tag != level_season


def season_hint(ingredient_name: str, ingredient: dict, level_season: str | None) -> str | None:
    """A rule-based, truthful nudge to probe — never a claim about this lot's actual quality."""
    if not is_off_season(ingredient, level_season):
        return None
    tag = ingredient["seasonal"]
    return (
        f"{ingredient_name}s don't usually grow well this time of year "
        f"({level_season or 'right now'}, not {tag}) — might be worth asking about freshness."
    )


def hidden_quality(
    ingredient_id: str, supplier_name: str, day: int, seed: int, off_season: bool, reliability: float
) -> float:
    """Deterministic 0..1 roll for this negotiation's specific batch condition."""
    key = f"{seed}:{day}:{supplier_name}:{ingredient_id}".encode()
    roll = int(hashlib.sha256(key).hexdigest(), 16) % 10_000 / 10_000.0  # 0..1, ignores off_season on purpose
    penalty = (0.35 if off_season else 0.0) + (1.0 - reliability) * 0.5
    return round(max(0.05, min(1.0, roll - penalty + 0.15)), 3)


def quality_shelf_multiplier(quality: float) -> float:
    """Map hidden quality to a shelf-life fraction: worst case ~40%, best 100%."""
    return round(0.4 + 0.6 * max(0.0, min(1.0, quality)), 3)
