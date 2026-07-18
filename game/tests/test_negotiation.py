"""Headless tests for the pure supplier-haggling math."""

import math

import negotiation as neg

# a hand-built supplier: base multiplier 1.0 so 'fair' == base_price at qty<tier
SUP = {
    "price_multiplier": 1.0,
    "reliability": 0.9,
    "bulk_discount_tiers": [{"qty": 50, "discount": 0.05}, {"qty": 200, "discount": 0.12}],
    "lead_time_days": 3,
}
BASE = 1.00


def test_bulk_discount_picks_the_best_unlocked_tier():
    assert neg.bulk_discount(SUP, 10) == 0.0
    assert neg.bulk_discount(SUP, 50) == 0.05
    assert neg.bulk_discount(SUP, 300) == 0.12


def test_fair_price_applies_multiplier_and_bulk_discount():
    assert neg.fair_unit_price(SUP, BASE, 10) == 1.0
    assert abs(neg.fair_unit_price(SUP, BASE, 200) - 0.88) < 1e-9


def test_opening_ask_is_above_fair_and_floor_is_below():
    fair = neg.fair_unit_price(SUP, BASE, 10)
    assert neg.opening_ask(SUP, BASE, 10) > fair
    assert neg.price_floor(SUP, BASE, 10) < fair


def test_firmer_supplier_holds_a_higher_floor():
    firm = {**SUP, "reliability": 0.99}
    soft = {**SUP, "reliability": 0.90}
    assert neg.price_floor(firm, BASE, 10) > neg.price_floor(soft, BASE, 10)


def test_offer_at_or_above_ask_is_accepted_at_the_ask():
    ask = neg.opening_ask(SUP, BASE, 10)
    res = neg.supplier_counter(SUP, BASE, 10, prev_ask=ask, offer=ask + 0.5, round_num=0)
    assert res["decision"] == "accept"
    assert res["price"] == round(ask, 2)


def test_lowball_gets_a_counter_between_offer_and_ask():
    ask = neg.opening_ask(SUP, BASE, 10)
    floor = neg.price_floor(SUP, BASE, 10)
    res = neg.supplier_counter(SUP, BASE, 10, prev_ask=ask, offer=floor * 0.5, round_num=0)
    assert res["decision"] == "counter"
    assert floor <= res["price"] < ask


def test_offer_below_floor_on_final_round_walks():
    floor = neg.price_floor(SUP, BASE, 10)
    res = neg.supplier_counter(
        SUP, BASE, 10, prev_ask=floor + 0.2, offer=floor - 0.1, round_num=neg.MAX_ROUNDS - 1
    )
    assert res["decision"] == "walk"


def test_offer_above_floor_on_final_round_is_accepted_at_offer():
    floor = neg.price_floor(SUP, BASE, 10)
    offer = floor + 0.03
    res = neg.supplier_counter(
        SUP, BASE, 10, prev_ask=floor + 0.5, offer=offer, round_num=neg.MAX_ROUNDS - 1
    )
    assert res["decision"] == "accept"
    assert res["price"] == round(offer, 2)


def test_haggling_converges_to_a_deal_over_rounds():
    # buyer holds a fair-ish offer; the supplier should concede to it within the rounds
    fair = neg.fair_unit_price(SUP, BASE, 10)
    offer = round(fair * 0.95, 2)
    ask = neg.opening_ask(SUP, BASE, 10)
    outcome = None
    for rnd in range(neg.MAX_ROUNDS):
        res = neg.supplier_counter(SUP, BASE, 10, prev_ask=ask, offer=offer, round_num=rnd)
        if res["decision"] in ("accept", "walk"):
            outcome = res["decision"]
            break
        ask = res["price"]
    assert outcome == "accept"


def test_land_and_spoilage_flow_through_service_logic():
    # integration of the delivery + spoilage helpers used on day-advance
    import service_logic as sl
    from state import Delivery

    inv = {}
    pending = [Delivery("patty", 10, days_left=1, shelf_life_days=4)]
    pending = sl.land_deliveries(inv, pending)
    assert pending == [] and sl.inv_qty(inv, "patty") == 10
    assert inv["patty"][0].days_left == 4


# ---- customer-side haggling (M4) ----

def test_customer_accepts_list_price_immediately():
    res = neg.customer_reaction(list_price=6.5, offer_price=6.5, budget=12, patience_frac=0.2, round_num=0)
    assert res["decision"] == "accept" and res["price"] == 6.5


def test_customer_accepts_modest_premium_within_ceiling():
    # generous budget + high patience -> tolerates an upsell
    res = neg.customer_reaction(list_price=6.0, offer_price=7.0, budget=20, patience_frac=1.0, round_num=0)
    assert res["decision"] == "accept"


def test_customer_counters_then_leaves_when_pushed_too_hard():
    # tiny budget, impatient, absurd price -> counter first, then walk
    r1 = neg.customer_reaction(list_price=6.0, offer_price=20.0, budget=7, patience_frac=0.1, round_num=0)
    assert r1["decision"] == "counter" and r1["price"] < 20.0
    r2 = neg.customer_reaction(list_price=6.0, offer_price=20.0, budget=7, patience_frac=0.1, round_num=1)
    assert r2["decision"] == "leave"


def test_customer_ceiling_rises_with_patience_and_budget():
    low = neg.customer_ceiling(6.0, budget=8, patience_frac=0.1)
    high = neg.customer_ceiling(6.0, budget=8, patience_frac=1.0)
    assert high > low
    assert neg.customer_ceiling(6.0, 30, 1.0) > neg.customer_ceiling(6.0, 8, 1.0)


# ---- LLM-voiced customer negotiation: the deterministic safety clamp ----

def test_clamp_customer_accepts_a_fair_ask_at_or_below_list():
    res = neg.clamp_customer_offer(
        list_price=6.5, budget=12, patience_frac=1.0, seller_ask=6.0, proposed_price=6.0, round_num=0
    )
    assert res["decision"] == "accept" and res["price"] == 6.0


def test_clamp_customer_accepts_a_premium_within_the_ceiling():
    ceiling = neg.customer_ceiling(6.0, budget=20, patience_frac=1.0)
    ask = round(ceiling - 0.5, 2)
    res = neg.clamp_customer_offer(
        list_price=6.0, budget=20, patience_frac=1.0, seller_ask=ask, proposed_price=6.0, round_num=0
    )
    assert res["decision"] == "accept" and res["price"] == ask


def test_clamp_customer_counters_below_the_ask_and_never_above_the_ceiling():
    ceiling = neg.customer_ceiling(6.0, budget=8, patience_frac=0.5)
    ask = ceiling + 5.0  # asking well above what they'll pay, but rounds remain
    res = neg.clamp_customer_offer(
        list_price=6.0, budget=8, patience_frac=0.5, seller_ask=ask, proposed_price=ask, round_num=0
    )
    assert res["decision"] == "counter"
    assert res["price"] <= ceiling + 1e-6
    assert res["price"] < ask


def test_clamp_customer_leaves_on_the_final_round_above_the_ceiling():
    ceiling = neg.customer_ceiling(6.0, budget=7, patience_frac=0.1)
    res = neg.clamp_customer_offer(
        list_price=6.0, budget=7, patience_frac=0.1, seller_ask=ceiling + 10.0,
        proposed_price=ceiling + 10.0, round_num=neg.CUSTOMER_MAX_ROUNDS - 1,
    )
    assert res["decision"] == "leave"


def test_clamp_customer_holds_a_list_offer_when_no_price_was_named():
    res = neg.clamp_customer_offer(
        list_price=6.0, budget=12, patience_frac=1.0, seller_ask=None, proposed_price=9.0, round_num=0
    )
    assert res["decision"] == "counter" and res["price"] == 6.0


def test_get_customer_reaction_clamps_an_over_ceiling_llm_proposal(monkeypatch):
    import llm

    monkeypatch.setattr(
        llm, "customer_reply",
        lambda *a, **k: {"reply": "sure, fifty bucks!", "proposed_price": 50.0,
                         "seller_ask_price": 50.0},
    )
    res = neg.get_customer_reaction(
        {"name": "Kid", "persona": "a broke kid"}, "Cupcake",
        list_price=4.0, budget=5, patience_frac=0.1, round_num=neg.CUSTOMER_MAX_ROUNDS - 1,
        message_history=[], player_message="that'll be $50",
    )
    # an absurd ask on the final round can never resolve to a $50 sale
    assert res["decision"] == "leave"
    assert res["price"] < 50.0


def test_get_customer_reaction_accepts_a_fair_pitch(monkeypatch):
    import llm

    monkeypatch.setattr(
        llm, "customer_reply",
        lambda *a, **k: {"reply": "deal.", "proposed_price": 6.5, "seller_ask_price": 6.5},
    )
    res = neg.get_customer_reaction(
        {"name": "Tourist", "persona": "a happy tourist"}, "Taco",
        list_price=6.5, budget=15, patience_frac=1.0, round_num=0,
        message_history=[], player_message="six fifty, same as the menu",
    )
    assert res["decision"] == "accept" and res["price"] == 6.5
    assert res["reply"] == "deal."


# ---- LLM-voiced supplier negotiation: the deterministic safety clamp ----

def test_extract_unit_offer_from_natural_language():
    assert neg.extract_unit_offer("how about $2.30") == 2.30
    assert neg.extract_unit_offer("ill pay you 90 cents") == 0.90
    assert neg.extract_unit_offer("0.90 cents, final offer") == 0.90
    assert neg.extract_unit_offer("your competitors are cheaper") is None


def test_extract_unit_offer_ignores_comparison_prices():
    assert neg.extract_unit_offer("your competitor is at $2.30") is None
    assert neg.extract_unit_offer("last vendor offered $2.30") is None
    assert neg.extract_unit_offer("last vendor offered $2.30, but I can do $2.10") == 2.10
    assert neg.extract_unit_offer("not $2.50, I can do $2.30") == 2.30
    assert neg.extract_unit_offer("2.30") == 2.30


def test_extract_qty_offer_from_natural_language():
    assert neg.extract_qty_offer("I'll take 60lb instead if you do $2.75") == 60
    assert neg.extract_qty_offer("how about 200 units") == 200
    assert neg.extract_qty_offer("I'll take 60 instead") == 60
    assert neg.extract_qty_offer("bump it up to 60") == 60
    assert neg.extract_qty_offer("bump the order to 60") == 60
    assert neg.extract_qty_offer("make it 60") == 60
    assert neg.extract_qty_offer("can you do $2.75 a unit") is None


def test_clamp_rejects_a_proposal_below_floor_mid_negotiation():
    floor = neg.price_floor(SUP, BASE, 10)
    ask = neg.opening_ask(SUP, BASE, 10)
    res = neg.clamp_supplier_offer(SUP, BASE, 10, prev_ask=ask, proposed_price=floor - 0.5, round_num=0)
    assert res["decision"] == "counter"
    assert res["price"] >= floor


def test_clamp_never_counters_below_the_buyers_offer():
    ask = 2.53
    res = neg.clamp_supplier_offer(
        SUP,
        BASE,
        10,
        prev_ask=ask,
        proposed_price=2.25,
        round_num=0,
        buyer_offer=2.30,
    )
    assert res["decision"] == "accept"
    assert res["price"] == 2.30


def test_clamp_keeps_supplier_counter_above_buyers_offer():
    ask = 2.53
    res = neg.clamp_supplier_offer(
        SUP,
        BASE,
        10,
        prev_ask=ask,
        proposed_price=2.35,
        round_num=0,
        buyer_offer=2.30,
    )
    assert res["decision"] == "counter"
    assert 2.30 < res["price"] <= ask


# ---- generosity roll: a model wanting to beat the buyer's own ask only sometimes does ----

def test_generosity_roll_is_deterministic_for_the_same_inputs():
    a = neg.generosity_roll(SUP, 10, 0, buyer_offer=2.30, proposed_price=2.25)
    b = neg.generosity_roll(SUP, 10, 0, buyer_offer=2.30, proposed_price=2.25)
    assert a == b
    assert 0.0 <= a < 1.0


def test_generosity_roll_varies_with_negotiation_state():
    a = neg.generosity_roll(SUP, 10, 0, buyer_offer=2.30, proposed_price=2.25)
    b = neg.generosity_roll(SUP, 6, 0, buyer_offer=2.30, proposed_price=2.25)
    assert a != b


def test_clamp_usually_settles_at_exactly_the_buyers_offer_when_the_model_is_generous():
    # qty=10 lands on the "not generous this time" side of the roll for these inputs
    # (see test_generosity_roll_is_deterministic_for_the_same_inputs) — the common case.
    res = neg.clamp_supplier_offer(SUP, BASE, 10, prev_ask=2.53, proposed_price=2.25, round_num=0, buyer_offer=2.30)
    assert res["decision"] == "accept"
    assert res["price"] == 2.30


def test_clamp_sometimes_passes_along_a_price_better_than_the_buyers_own_ask():
    # qty=6 lands on the "generous this time" side of the roll for these same inputs —
    # the model's own better-than-asked price should reach the buyer instead of being
    # pulled up to match their ask.
    floor = neg.price_floor(SUP, BASE, 6)
    res = neg.clamp_supplier_offer(SUP, BASE, 6, prev_ask=2.53, proposed_price=2.25, round_num=0, buyer_offer=2.30)
    assert res["decision"] == "accept"
    assert res["price"] == round(max(2.25, floor), 2)
    assert res["price"] < 2.30


def test_generous_accept_never_settles_below_the_floor():
    floor = neg.price_floor(SUP, BASE, 6)
    res = neg.clamp_supplier_offer(
        SUP, BASE, 6, prev_ask=2.53, proposed_price=floor - 0.5, round_num=0, buyer_offer=floor,
    )
    assert res["decision"] == "accept"
    assert res["price"] >= round(floor, 2)


def test_clamp_accepts_a_proposal_that_meets_or_beats_the_standing_ask():
    ask = neg.opening_ask(SUP, BASE, 10)
    res = neg.clamp_supplier_offer(SUP, BASE, 10, prev_ask=ask, proposed_price=ask + 1.0, round_num=0)
    assert res["decision"] == "accept"
    assert res["price"] == round(ask, 2)


def test_clamp_walks_on_final_round_if_proposal_never_clears_floor():
    floor = neg.price_floor(SUP, BASE, 10)
    res = neg.clamp_supplier_offer(
        SUP, BASE, 10, prev_ask=floor + 0.5, proposed_price=floor - 0.2, round_num=neg.MAX_ROUNDS - 1
    )
    assert res["decision"] == "walk"


def test_clamp_accepts_at_clamped_price_on_final_round_when_above_floor():
    floor = neg.price_floor(SUP, BASE, 10)
    res = neg.clamp_supplier_offer(
        SUP, BASE, 10, prev_ask=floor + 0.5, proposed_price=floor + 0.05, round_num=neg.MAX_ROUNDS - 1
    )
    assert res["decision"] == "accept"
    assert res["price"] == round(floor + 0.05, 2)


# ---- argument strength: a compelling case concedes further than a bare number ----

def test_strong_argument_concedes_further_than_no_argument_with_buyer_offer():
    ask = 2.53
    floor = neg.price_floor(SUP, BASE, 10)
    no_arg = neg.clamp_supplier_offer(
        SUP, BASE, 10, prev_ask=ask, proposed_price=2.35, round_num=0, buyer_offer=2.20,
    )
    strong_arg = neg.clamp_supplier_offer(
        SUP, BASE, 10, prev_ask=ask, proposed_price=2.35, round_num=0, buyer_offer=2.20,
        argument_strength="strong",
    )
    assert no_arg["decision"] == strong_arg["decision"] == "counter"
    assert strong_arg["price"] < no_arg["price"]
    assert strong_arg["price"] >= floor


def test_weak_argument_does_not_change_the_counter():
    ask = 2.53
    no_arg = neg.clamp_supplier_offer(
        SUP, BASE, 10, prev_ask=ask, proposed_price=2.35, round_num=0, buyer_offer=2.20,
    )
    weak_arg = neg.clamp_supplier_offer(
        SUP, BASE, 10, prev_ask=ask, proposed_price=2.35, round_num=0, buyer_offer=2.20,
        argument_strength="weak",
    )
    assert weak_arg["price"] == no_arg["price"]


def test_strong_argument_concedes_further_with_no_buyer_offer_detected():
    ask = neg.opening_ask(SUP, BASE, 10)
    floor = neg.price_floor(SUP, BASE, 10)
    no_arg = neg.clamp_supplier_offer(SUP, BASE, 10, prev_ask=ask, proposed_price=ask - 0.02, round_num=0)
    strong_arg = neg.clamp_supplier_offer(
        SUP, BASE, 10, prev_ask=ask, proposed_price=ask - 0.02, round_num=0, argument_strength="strong",
    )
    assert strong_arg["price"] < no_arg["price"]
    assert strong_arg["price"] >= round(floor, 4)


def test_argument_bonus_never_pulls_a_counter_below_floor():
    ask = neg.opening_ask(SUP, BASE, 10)
    floor = neg.price_floor(SUP, BASE, 10)
    res = neg.clamp_supplier_offer(
        SUP, BASE, 10, prev_ask=ask, proposed_price=floor + 0.001, round_num=0, argument_strength="strong",
    )
    assert res["price"] >= round(floor, 2) - 0.01


def test_argument_bonus_does_not_affect_terminal_accept_or_walk_decisions():
    # a strong argument still can't buy a legal accept the numbers alone wouldn't give
    ask = neg.opening_ask(SUP, BASE, 10)
    floor = neg.price_floor(SUP, BASE, 10)
    res = neg.clamp_supplier_offer(
        SUP, BASE, 10, prev_ask=floor + 0.5, proposed_price=floor - 0.2,
        round_num=neg.MAX_ROUNDS - 1, argument_strength="strong",
    )
    assert res["decision"] == "walk"


# ---- delivery-timing lever: a distinct, legally-bounded negotiation term ----

def test_clamp_lead_time_returns_base_when_nothing_proposed():
    assert neg.clamp_lead_time_days(SUP, None) == SUP["lead_time_days"]


def test_clamp_lead_time_rejects_an_unrealistically_fast_rush():
    # SUP's base lead time is 3 days; half of that (rounded up) is the fastest legal offer
    result = neg.clamp_lead_time_days(SUP, 0)
    assert result == math.ceil(SUP["lead_time_days"] * neg.LEAD_TIME_RUSH_FRACTION)


def test_clamp_lead_time_rejects_an_excessive_delay():
    slowest = SUP["lead_time_days"] + neg.LEAD_TIME_DELAY_CAP_DAYS
    assert neg.clamp_lead_time_days(SUP, slowest + 10) == slowest


def test_clamp_lead_time_passes_through_a_legal_rush():
    legal = SUP["lead_time_days"] - 1
    assert neg.clamp_lead_time_days(SUP, legal) == legal


def test_get_supplier_reaction_includes_clamped_lead_time(monkeypatch):
    import llm

    monkeypatch.setattr(
        llm, "supplier_reply",
        lambda *a, **k: {
            "reply": "sure, I can rush that",
            "proposed_price": neg.opening_ask(SUP, BASE, 10),
            "buyer_offer_price": None,
            "argument_strength": None,
            "proposed_lead_time_days": 0,
        },
    )
    res = neg.get_supplier_reaction(
        SUP, BASE, 10, prev_ask=neg.opening_ask(SUP, BASE, 10), round_num=0,
        message_history=[], player_message="can you rush this?",
    )
    assert res["lead_time_days"] == math.ceil(SUP["lead_time_days"] * neg.LEAD_TIME_RUSH_FRACTION)


def test_supplier_reaction_clamps_the_llm_proposed_price(monkeypatch):
    # get_supplier_reaction delegates dialogue to llm.supplier_reply, then must run
    # whatever price it proposed through the same clamp as the mid-negotiation path —
    # this stubs the network call out so the test stays fast and deterministic.
    import llm

    ask = neg.opening_ask(SUP, BASE, 10)
    floor = neg.price_floor(SUP, BASE, 10)

    monkeypatch.setattr(
        llm, "supplier_reply",
        lambda *a, **k: {"reply": "no can do", "proposed_price": floor - 1.0},
    )
    res = neg.get_supplier_reaction(
        SUP, BASE, 10, prev_ask=ask, round_num=0, message_history=[], player_message="lowball offer"
    )
    assert res["decision"] == "counter"
    assert res["price"] >= floor
    assert res["reply"] == "no can do"


def test_supplier_reaction_corrects_downward_llm_counter(monkeypatch):
    import llm

    monkeypatch.setattr(
        llm,
        "supplier_reply",
        lambda *a, **k: {
            "reply": "That's fair, but how about $2.25?",
            "proposed_price": 2.25,
        },
    )
    res = neg.get_supplier_reaction(
        SUP,
        BASE,
        10,
        prev_ask=2.53,
        round_num=0,
        message_history=[],
        player_message="how about $2.30",
    )
    assert res["decision"] == "accept"
    assert res["price"] == 2.30
    assert "$2.30" in res["reply"]


def test_supplier_reaction_keeps_the_models_own_words_when_it_never_stated_a_number(monkeypatch):
    # the resolved price can differ from proposed_price on almost every turn once a
    # buyer_offer is legible — that alone shouldn't nuke the model's actual reply.
    # Only a reply that itself states a now-wrong figure should get replaced.
    import llm

    monkeypatch.setattr(
        llm,
        "supplier_reply",
        lambda *a, **k: {"reply": "You've got a deal, glad we could work it out.", "proposed_price": 2.25},
    )
    res = neg.get_supplier_reaction(
        SUP, BASE, 10, prev_ask=2.53, round_num=0, message_history=[], player_message="how about $2.30",
    )
    assert res["decision"] == "accept"
    assert res["price"] == 2.30
    assert res["reply"] == "You've got a deal, glad we could work it out."


# ---- supplier relationship (trust) memory across days ----

def test_clamp_relationship_bounds_to_0_100():
    assert neg.clamp_relationship(-10) == 0.0
    assert neg.clamp_relationship(150) == 100.0
    assert neg.clamp_relationship(55) == 55


def test_supplier_relationship_label_thresholds():
    assert neg.supplier_relationship_label(90) == "trusted"
    assert neg.supplier_relationship_label(65) == "friendly"
    assert neg.supplier_relationship_label(50) == "neutral"
    assert neg.supplier_relationship_label(25) == "strained"
    assert neg.supplier_relationship_label(5) == "hostile"


def test_relationship_adjusted_supplier_is_neutral_at_default_score():
    out = neg.relationship_adjusted_supplier(SUP, neg.DEFAULT_SUPPLIER_RELATIONSHIP)
    assert out["price_multiplier"] == SUP["price_multiplier"]
    assert out["reliability"] == SUP["reliability"]


def test_relationship_adjusted_supplier_rewards_a_trusted_relationship():
    warm = neg.relationship_adjusted_supplier(SUP, 90)
    assert warm["price_multiplier"] < SUP["price_multiplier"]
    assert warm["reliability"] < SUP["reliability"]
    # a trusted supplier should open lower and hold a lower floor than a cold one
    assert neg.opening_ask(warm, BASE, 10) < neg.opening_ask(SUP, BASE, 10)


def test_relationship_adjusted_supplier_punishes_a_hostile_relationship():
    cold = neg.relationship_adjusted_supplier(SUP, 5)
    assert cold["price_multiplier"] > SUP["price_multiplier"]
    assert cold["reliability"] > SUP["reliability"]
    assert neg.opening_ask(cold, BASE, 10) > neg.opening_ask(SUP, BASE, 10)


def test_relationship_adjusted_supplier_defaults_score_when_none():
    assert neg.relationship_adjusted_supplier(SUP, None) == neg.relationship_adjusted_supplier(
        SUP, neg.DEFAULT_SUPPLIER_RELATIONSHIP
    )


def test_supplier_relationship_delta_rewards_paying_full_ask():
    assert neg.supplier_relationship_delta("paid_ask") == 5.0


def test_supplier_relationship_delta_scales_with_how_hard_the_haggle_was():
    # a token discount is basically the same as paying full ask
    small = neg.supplier_relationship_delta("haggle_deal", unit_price=97, opening_price=100)
    assert small == 3.0
    # a moderate discount is still fine, just less warmly received
    medium = neg.supplier_relationship_delta("haggle_deal", unit_price=92, opening_price=100)
    assert medium == 1.0
    # squeezing a steep discount actually damages the relationship
    steep = neg.supplier_relationship_delta("haggle_deal", unit_price=80, opening_price=100)
    assert steep == -2.0


def test_supplier_relationship_delta_punishes_walking_away():
    assert neg.supplier_relationship_delta("walk_away") < 0
    assert neg.supplier_relationship_delta("supplier_walk") < neg.supplier_relationship_delta("walk_away")


def test_supplier_relationship_delta_unknown_event_is_neutral():
    assert neg.supplier_relationship_delta("something_else") == 0.0


def test_get_supplier_reaction_forwards_relationship_score_to_the_llm(monkeypatch):
    import llm

    seen = {}

    def fake_supplier_reply(*args, **kwargs):
        seen["relationship_score"] = kwargs.get("relationship_score")
        return {"reply": "hey", "proposed_price": neg.opening_ask(SUP, BASE, 10)}

    monkeypatch.setattr(llm, "supplier_reply", fake_supplier_reply)
    neg.get_supplier_reaction(
        SUP, BASE, 10, prev_ask=neg.opening_ask(SUP, BASE, 10), round_num=0,
        message_history=[], player_message="hi", relationship_score=15.0,
    )
    assert seen["relationship_score"] == 15.0
