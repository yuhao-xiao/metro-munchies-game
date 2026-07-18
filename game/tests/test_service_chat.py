"""Scene-flow test for the LLM-voiced customer haggle at the service window.

Mocks llm.customer_reply so the flow is deterministic and makes no network calls —
negotiation.get_customer_reaction's clamping is covered by test_negotiation.py;
this test only checks ServiceScene wires the chat messages/decisions through
correctly (transcript, accept -> sale, counter -> new offer, leave -> closed).
"""

import os
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
import pygame

pygame.init()
pygame.display.set_mode((1, 1))

import pytest

import llm
import negotiation as neg
import ui
from engine.assets import AssetStore
from engine.components import Carry, Customer
from engine.input import InputState
from engine.scene import SceneManager
from state import RunState
from scenes.service_scene import HAGGLE_TIME_SCALE, ServiceScene


class FakeGame:
    def __init__(self):
        self.scenes = SceneManager(self)
        self.assets = AssetStore()


def _service():
    game = FakeGame()
    run = RunState(day=1)
    scene = ServiceScene(game, run)
    scene.prev_input = InputState.poll()
    return scene, run


def _open_haggle(scene):
    """Spawn a customer, mark their order taken, hand the chef the plated dish,
    then open the register on them. Returns (customer_entity, recipe_id)."""
    recipe = next(iter(scene.makeable))
    scene._spawn_customer("customer_student")
    c = scene._customers()[-1]
    cust = c.get(Customer)
    cust.state = "ordered"
    cust.order_recipe = recipe
    scene.chef.get(Carry).items = [recipe]
    scene._open_register(scene.chef.get(Carry))
    return c, recipe


def _send_and_settle(scene, text):
    """Send a pitch, wait for the background worker, then fold the reply in on
    the main thread the way ServiceScene.update() would."""
    scene.haggle["input_text"] = text
    scene._haggle_send()
    for _ in range(500):
        if scene.haggle is None or scene.haggle["result"] is not None:
            break
        time.sleep(0.005)
    if scene.haggle is not None:
        scene._haggle_poll()


def test_open_register_starts_a_chat_overlay():
    scene, run = _service()
    _, recipe = _open_haggle(scene)
    assert scene.haggle is not None
    assert scene.haggle["recipe"] == recipe
    assert scene.haggle["chat"][0][0] == "them"  # customer opens the conversation
    assert scene.haggle["offer"] == round(scene.makeable[recipe]["sell_price"], 2)


def test_open_register_does_not_anchor_the_list_price_in_the_opening_line():
    scene, run = _service()
    _, recipe = _open_haggle(scene)
    list_price = round(scene.makeable[recipe]["sell_price"], 2)
    opener = scene.haggle["chat"][0][1]
    assert f"${list_price:.2f}" not in opener  # no preset price shown to anchor on
    assert "$" not in opener


def test_haggle_send_resolves_an_accept_into_a_sale(monkeypatch):
    scene, run = _service()
    _, recipe = _open_haggle(scene)
    list_price = round(scene.makeable[recipe]["sell_price"], 2)

    monkeypatch.setattr(
        llm, "customer_reply",
        lambda *a, **k: {"reply": "Deal!", "proposed_price": list_price,
                         "seller_ask_price": list_price},
    )
    cash_before = run.cash
    _send_and_settle(scene, "Fair price, same as the menu.")

    assert scene.haggle is None  # accept closes the overlay via _complete_sale
    assert run.cash > cash_before
    assert run.today["served"] == 1
    assert recipe not in scene.chef.get(Carry).items


def test_haggle_counter_keeps_overlay_and_updates_the_standing_offer(monkeypatch):
    scene, run = _service()
    _open_haggle(scene)

    # an absurd ask well above the customer's ceiling, with rounds to spare, must
    # come back as a counter capped at the ceiling rather than a $99 sale.
    monkeypatch.setattr(
        llm, "customer_reply",
        lambda *a, **k: {"reply": "That's steep.", "proposed_price": 99.0,
                         "seller_ask_price": 99.0},
    )
    _send_and_settle(scene, "This is gourmet, $99.")

    assert scene.haggle is not None
    assert scene.haggle["chat"][-2] == ("you", "This is gourmet, $99.")
    assert scene.haggle["chat"][-1][0] == "them"
    assert scene.haggle["round"] == 1
    assert scene.haggle["offer"] < 99.0


def test_haggle_counter_shows_an_unsatisfied_mood(monkeypatch):
    scene, run = _service()
    _open_haggle(scene)
    assert scene._haggle_mood()[0] == "Listening"  # neutral before any pushback

    monkeypatch.setattr(
        llm, "customer_reply",
        lambda *a, **k: {"reply": "That's steep.", "proposed_price": 99.0,
                         "seller_ask_price": 99.0},
    )
    _send_and_settle(scene, "This is gourmet, $99.")

    label, color = scene._haggle_mood()
    assert label in ("Unconvinced", "Impatient", "Fed up")  # visibly not satisfied
    assert color in (ui.WARN, ui.BAD)


def test_haggle_leave_closes_overlay_and_dings_reputation(monkeypatch):
    scene, run = _service()
    _open_haggle(scene)
    scene.haggle["round"] = neg.CUSTOMER_MAX_ROUNDS - 1  # final round
    rep_before = run.reputation

    monkeypatch.setattr(
        llm, "customer_reply",
        lambda *a, **k: {"reply": "No way.", "proposed_price": 99.0, "seller_ask_price": 99.0},
    )
    _send_and_settle(scene, "final answer: $99")

    assert scene.haggle is None
    assert run.reputation < rep_before
    assert run.today["served"] == 0


def test_haggle_send_survives_a_network_error(monkeypatch):
    scene, run = _service()
    _open_haggle(scene)

    def boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(llm, "customer_reply", boom)
    _send_and_settle(scene, "any pitch")

    assert scene.haggle is not None
    assert scene.haggle["chat"][-1][0] == "system"
    assert not scene.haggle["sending"]
    assert run.today["served"] == 0


def test_update_folds_in_a_finished_background_reply(monkeypatch):
    # the async path: _haggle_send returns immediately; the reply lands via update()
    scene, run = _service()
    _, recipe = _open_haggle(scene)
    list_price = round(scene.makeable[recipe]["sell_price"], 2)
    monkeypatch.setattr(
        llm, "customer_reply",
        lambda *a, **k: {"reply": "Deal!", "proposed_price": list_price,
                         "seller_ask_price": list_price},
    )
    scene.haggle["input_text"] = "sounds good"
    scene._haggle_send()
    assert scene.haggle["sending"] is True  # not resolved synchronously

    for _ in range(500):
        scene.update(0.001)
        if scene.haggle is None:
            break
        time.sleep(0.002)

    assert scene.haggle is None
    assert run.today["served"] == 1


def test_accept_button_sells_at_the_standing_offer():
    scene, run = _service()
    _open_haggle(scene)
    scene._haggle_click(scene._haggle_buttons()["accept"].center)
    assert scene.haggle is None
    assert run.today["served"] == 1


def test_back_button_closes_the_overlay_without_selling():
    scene, run = _service()
    _open_haggle(scene)
    scene._haggle_click(scene._haggle_buttons()["back"].center)
    assert scene.haggle is None
    assert run.today["served"] == 0


def test_rush_crawls_to_one_tenth_speed_while_haggling():
    scene, run = _service()
    _open_haggle(scene)
    elapsed_before = scene.elapsed
    scene.update(1.0)
    assert scene.elapsed - elapsed_before == pytest.approx(HAGGLE_TIME_SCALE)
