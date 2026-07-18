"""Headless tests for the pure hidden-quality / seasonal-hint math."""

import sourcing_risk as sr

TOMATO = {"name": "Tomato", "seasonal": "summer"}
BUN = {"name": "Burger Bun", "seasonal": False}


def test_is_off_season_true_when_tag_mismatches_level_season():
    assert sr.is_off_season(TOMATO, "autumn") is True
    assert sr.is_off_season(TOMATO, "summer") is False


def test_is_off_season_false_for_non_seasonal_ingredient():
    assert sr.is_off_season(BUN, "autumn") is False


def test_season_hint_is_none_when_in_season_or_year_round():
    assert sr.season_hint("Tomato", TOMATO, "summer") is None
    assert sr.season_hint("Burger Bun", BUN, "autumn") is None


def test_season_hint_names_the_ingredient_when_off_season():
    hint = sr.season_hint("Tomato", TOMATO, "autumn")
    assert hint is not None
    assert "Tomato" in hint


def test_hidden_quality_is_deterministic_for_the_same_inputs():
    a = sr.hidden_quality("tomato", "Green Acres Farm", 3, 42, True, 0.9)
    b = sr.hidden_quality("tomato", "Green Acres Farm", 3, 42, True, 0.9)
    assert a == b


def test_hidden_quality_is_lower_or_equal_off_season_than_in_season():
    # the hash key ignores off_season on purpose, so only the penalty differs —
    # off-season should never roll higher than in-season for the same batch.
    reliability = 0.99
    pairs = [
        (
            sr.hidden_quality("tomato", "Test Farm", day, 42, True, reliability),
            sr.hidden_quality("tomato", "Test Farm", day, 42, False, reliability),
        )
        for day in range(20)
    ]
    assert all(off <= on for off, on in pairs)
    assert any(off < on for off, on in pairs)


def test_hidden_quality_stays_in_bounds():
    for day in range(30):
        q = sr.hidden_quality("berries", "Some Supplier", day, 7, True, 0.90)
        assert 0.05 <= q <= 1.0


def test_quality_shelf_multiplier_bounds():
    assert sr.quality_shelf_multiplier(0.0) == 0.4
    assert sr.quality_shelf_multiplier(1.0) == 1.0
    assert sr.quality_shelf_multiplier(0.5) == 0.7
