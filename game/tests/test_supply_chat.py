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
