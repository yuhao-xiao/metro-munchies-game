"""Headless tests for the pure supplier-haggling math."""

import negotiation as neg

# a hand-built supplier: base multiplier 1.0 so 'fair' == base_price at qty<tier
SUP = {
    "price_multiplier": 1.0,
    "reliability": 0.9,
    "bulk_discount_tiers": [{"qty": 50, "discount": 0.05}, {"qty": 200, "discount": 0.12}],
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


# ---- LLM-voiced supplier negotiation: the deterministic safety clamp ----

def test_extract_unit_offer_from_natural_language():
    assert neg.extract_unit_offer("how about $2.30") == 2.30
    assert neg.extract_unit_offer("ill pay you 90 cents") == 0.90
    assert neg.extract_unit_offer("0.90 cents, final offer") == 0.90
    assert neg.extract_unit_offer("your competitors are cheaper") is None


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
