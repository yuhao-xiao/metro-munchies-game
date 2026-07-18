"""Scene-flow test for the LLM-voiced supply-chat negotiation (headless, dummy SDL).

Mocks llm.supplier_reply so the flow is deterministic and makes no network calls —
negotiation.get_supplier_reaction's clamping is already covered by
test_negotiation.py; this test only checks SupplyScene wires messages/decisions
through correctly.
"""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
import pygame

pygame.init()
pygame.display.set_mode((1, 1))

import content
import llm
from engine.assets import AssetStore
from engine.input import InputState
from engine.scene import SceneManager
from state import RunState
from scenes.supply_scene import SupplyScene, _chat_log_lines


class FakeFont:
    def size(self, s):
        return (len(s) * 10, 10)


class FakeGame:
    def __init__(self):
        self.scenes = SceneManager(self)
        self.assets = AssetStore()


def _open_first_ingredient(day=1):
    game = FakeGame()
    run = RunState(day=day)
    scene = SupplyScene(game, run)
    scene.prev_input = InputState.poll()
    sid = scene.unlocked[0]
    scene._open_deal(sid)
    ing = scene._dsupplier()["sells"][0]
    scene._pick_ingredient(ing)
    return scene, run


def test_send_message_appends_transcript_and_applies_clamped_decision(monkeypatch):
    scene, run = _open_first_ingredient()
    ask_before = scene.deal["ask"]

    monkeypatch.setattr(
        llm, "supplier_reply",
        lambda *a, **k: {"reply": "Deal, that works.", "proposed_price": ask_before + 1.0},
    )
    scene.deal["input_text"] = "I can pay your asking price."
    scene._send_message()

    assert scene.deal["chat"][-2] == ("you", "I can pay your asking price.")
    assert scene.deal["chat"][-1] == ("them", "Deal, that works.")
    # a proposal at/above the standing ask clamps to an instant accept -> purchase resolves
    assert run.cash < 200.0
    assert scene.deal["mode"] == "pick"


def test_send_message_survives_a_network_error(monkeypatch):
    scene, run = _open_first_ingredient()

    def boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(llm, "supplier_reply", boom)
    scene.deal["input_text"] = "any offer"
    scene._send_message()

    assert scene.deal["chat"][-1][0] == "system"
    assert not scene.deal["sending"]
    assert run.cash == 200.0  # no deal resolved


def test_accept_button_buys_at_the_standing_ask():
    scene, run = _open_first_ingredient()
    scene._deal_click(scene._deal_haggle_buttons()["accept"].center)
    assert run.cash < 200.0
    assert scene.deal["mode"] == "pick"


def test_chat_log_lines_wrap_long_supplier_replies_to_box_width():
    font = FakeFont()
    lines = _chat_log_lines(
        [
            ("them", "That's a fair offer, but I'm looking for a bit more. How about I let it go for $0.92 per unit today?"),
        ],
        font,
        max_width=220,
        max_lines=8,
    )

    assert len(lines) > 1
    assert all(font.size(line)[0] <= 220 for _, line in lines)


def test_picking_an_off_season_ingredient_shows_the_hint_and_rolls_hidden_quality():
    # day_01 is authored as "summer"; pumpkin is tagged "seasonal": "autumn" in
    # content/ingredients.json — off-season here, so it should surface the probe
    # hint and a hidden_quality roll.
    game = FakeGame()
    run = RunState(day=1)
    scene = SupplyScene(game, run)
    sid = next(s for s in scene.unlocked if "pumpkin" in scene.suppliers[s]["sells"])
    scene._open_deal(sid)
    scene._pick_ingredient("pumpkin")

    assert scene.deal["hint"] is not None
    assert "Pumpkin" in scene.deal["hint"]
    assert scene.deal["chat"][1] == ("system", scene.deal["hint"])
    assert scene.deal["hidden_quality"] is not None


def test_buy_shortens_shelf_life_for_a_low_hidden_quality_lot(monkeypatch):
    import sourcing_risk as sr

    scene, run = _open_first_ingredient()
    ing = scene.deal["sel_ing"]
    monkeypatch.setattr(sr, "quality_shelf_multiplier", lambda q: 0.5)
    scene._accept_ask()

    full_shelf = content.ingredients()[ing]["shelf_life_days"]
    lots = run.inventory.get(ing) or [
        lot for d in run.pending_deliveries if d.ingredient == ing for lot in [d]
    ]
    assert lots
    got_shelf = lots[0].days_left if hasattr(lots[0], "days_left") else lots[0].shelf_life_days
    assert got_shelf < full_shelf


# ---- supplier trust: wired into the LLM call, the deal terms, and the meter ----

def test_send_message_forwards_the_current_trust_score_to_the_llm(monkeypatch):
    scene, run = _open_first_ingredient()
    sid = scene.deal["supplier"]
    run.supplier_relationships[sid] = 12.0
    ask_before = scene.deal["ask"]

    seen = {}

    def fake_supplier_reply(*args, **kwargs):
        seen["relationship_score"] = kwargs.get("relationship_score")
        return {"reply": "fine.", "proposed_price": ask_before + 1.0}

    monkeypatch.setattr(llm, "supplier_reply", fake_supplier_reply)
    scene.deal["input_text"] = "I can pay your asking price."
    scene._send_message()

    assert seen["relationship_score"] == 12.0


def test_paying_full_ask_raises_trust_and_walking_away_lowers_it():
    scene, run = _open_first_ingredient()
    sid = scene.deal["supplier"]
    before = scene._supplier_relationship(sid)

    scene._accept_ask()
    assert scene._supplier_relationship(sid) > before

    scene._pick_ingredient(scene._dsupplier()["sells"][0])
    mid = scene._supplier_relationship(sid)
    scene._deal_click(scene._deal_haggle_buttons()["walk"].center)
    assert scene._supplier_relationship(sid) < mid


def test_walking_away_records_only_one_relationship_hit_per_negotiation():
    scene, run = _open_first_ingredient()
    sid = scene.deal["supplier"]

    scene._record_relationship("walk_away")
    after_first = run.supplier_relationships[sid]
    scene._record_relationship("walk_away")

    assert run.supplier_relationships[sid] == after_first


# ---- quantity offered mid-chat actually changes the real order ----

def test_bumping_qty_in_a_chat_message_changes_the_real_order_and_ask(monkeypatch):
    # produce_farm's min_order is 20 with a bulk tier at 50+ (see content/suppliers.json) —
    # bumping past that tier mid-chat should lower the per-unit ask, not just narrate it.
    game = FakeGame()
    run = RunState(day=1)
    scene = SupplyScene(game, run)
    scene.prev_input = InputState.poll()
    scene._open_deal("produce_farm")
    scene._pick_ingredient(scene._dsupplier()["sells"][0])
    ask_at_original_qty = scene.deal["ask"]
    round_before = scene.deal["round"]

    monkeypatch.setattr(
        llm, "supplier_reply",
        lambda *a, **k: {"reply": "Sixty works for me too.", "proposed_price": a[2] + 1},  # a[2] == floor
    )
    scene.deal["input_text"] = "I'll take 60 instead if you do a better rate"
    scene._send_message()

    assert scene.deal["qty"] == 60
    assert scene.deal["ask"] < ask_at_original_qty
    assert scene.deal["round"] == round_before  # patience isn't reset by a qty bump
    assert any("Order size updated to 60" in msg for who, msg in scene.deal["chat"] if who == "system")


def test_a_qty_bump_below_min_order_is_ignored():
    scene, run = _open_first_ingredient()
    qty_before, ask_before = scene.deal["qty"], scene.deal["ask"]
    scene._apply_qty_offer_in_message("nah, just 1 unit")
    assert scene.deal["qty"] == qty_before
    assert scene.deal["ask"] == ask_before


# ---- delivery timing negotiated mid-chat actually changes the real delivery ----

def test_rushed_delivery_negotiated_in_chat_changes_the_actual_delivery(monkeypatch):
    # produce_farm has a non-zero lead_time_days (see content/suppliers.json), so a
    # rush actually has room to shorten it — unlike a same-day/in-stock supplier.
    game = FakeGame()
    run = RunState(day=1)
    scene = SupplyScene(game, run)
    scene.prev_input = InputState.poll()
    scene._open_deal("produce_farm")
    scene._pick_ingredient(scene._dsupplier()["sells"][0])
    base_lead = scene._dsupplier()["lead_time_days"]
    assert base_lead > 0
    ask_before = scene.deal["ask"]

    monkeypatch.setattr(
        llm, "supplier_reply",
        lambda *a, **k: {
            "reply": "I can rush that for you.",
            "proposed_price": ask_before,
            "buyer_offer_price": None,
            "argument_strength": None,
            "proposed_lead_time_days": 0,
        },
    )
    scene.deal["input_text"] = "Can you rush this delivery?"
    scene._send_message()

    assert scene.deal["lead_time_days"] < base_lead
    assert any("Delivery timing updated" in msg for who, msg in scene.deal["chat"] if who == "system")

    ing = scene.deal["sel_ing"]
    negotiated_lead = scene.deal["lead_time_days"]
    scene._accept_ask()
    delivery = next(d for d in run.pending_deliveries if d.ingredient == ing)
    assert delivery.days_left == negotiated_lead


def test_lead_time_defaults_to_supplier_base_without_any_chat():
    scene, run = _open_first_ingredient()
    assert scene.deal["lead_time_days"] == scene._dsupplier()["lead_time_days"]


def test_supplier_relationship_changes_the_next_opening_ask():
    scene, run = _open_first_ingredient()
    sid = scene.deal["supplier"]
    ing = scene.deal["sel_ing"]
    neutral_ask = scene.deal["ask"]

    scene.deal["mode"] = "pick"
    run.supplier_relationships[sid] = 90.0
    scene._pick_ingredient(ing)

    assert scene.deal["ask"] < neutral_ask
