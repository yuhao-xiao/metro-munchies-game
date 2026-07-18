"""Supply phase: a walkable supplier market.

Walk the chef between supplier stalls and press E to haggle at each. Selection
is spatial (mirrors ServiceScene's top-down movement + interaction overlay)
instead of a click-through menu, so stocking the truck reads as visiting real
suppliers. Haggling itself is a typed chat with the supplier: the player's
message and the running history go to ``negotiation.get_supplier_reaction``,
which gets the LLM's in-character reply and proposed price, then clamps that
price to a legal accept/counter/walk via ``negotiation.clamp_supplier_offer``
before it's ever treated as real. Per-stall state (quantity, round, chat
transcript) lives in ``self.deal``.

Coordinate convention matches ServiceScene: an entity with a Collider has its
Transform at the collider's TOP-LEFT; ``_center()`` converts to a centre point
for distance checks and centred blits.
"""

import math

import pygame

import content
import negotiation as neg
import service_logic as sl
import ui
from engine import config
from engine.components import (
    Collider,
    Sprite,
    Stall,
    TopDownControlled,
    Transform,
    Velocity,
)
from engine.entity import Entity
from engine.systems import (
    collision_x_system,
    collision_y_system,
    movement_x_system,
    movement_y_system,
    topdown_input_system,
)
from scenes.base import GameScene
from state import Delivery

MARKET_INTERIOR = pygame.Rect(60, 90, 680, 320)  # walkable market floor (top-left origin)
WALL = 22
MARKET_SPEED = 190.0
INTERACT_RANGE = 90.0
DEAL_BOX = pygame.Rect(120, 60, 560, 500)  # negotiation overlay panel
CHAT_LOG_MAX_LINES = 8  # visible wrapped message lines above the text-entry box
CHAT_INPUT_MAX = 140  # characters


def _chat_log_lines(chat: list[tuple[str, str]], font, max_width: int, max_lines: int) -> list[tuple[str, str]]:
    lines = []
    for speaker, msg in chat:
        prefix = {"you": "You: ", "them": "", "system": "* "}[speaker]
        for line in ui.wrap_text_lines(f"{prefix}{msg}", font, max_width):
            lines.append((speaker, line))
    return lines[-max_lines:]


def _center(e: Entity) -> tuple[float, float]:
    t, c = e.get(Transform), e.get(Collider)
    if c:
        return (t.x + c.w / 2, t.y + c.h / 2)
    return (t.x, t.y)


class SupplyScene(GameScene):
    def __init__(self, game, run):
        super().__init__(game, run)
        self.level = content.day(run.day)
        self.unlocked = self.level["unlocked_suppliers"]
        self.suppliers = content.suppliers()
        self.want_interact = False
        self.cur_input = None
        self.deal = None  # active negotiation overlay dict, or None while walking
        self.toast = "Walk to a stall and press E to haggle. EXIT leads to the kitchen."
        self.toast_t = 4.0
        self.entities: list[Entity] = []
        self._build_market()

    # ---- setup ----
    def _build_market(self) -> None:
        self.player = (
            Entity()
            .add(Transform(MARKET_INTERIOR.left + 20, MARKET_INTERIOR.bottom - 60))
            .add(Velocity())
            .add(Collider(40, 40))
            .add(TopDownControlled(MARKET_SPEED))
            .add(Sprite(content.asset_path("assets/images/characters/chef_player.png")))
        )
        self.entities.append(self.player)

        for r in (
            pygame.Rect(MARKET_INTERIOR.left - WALL, MARKET_INTERIOR.top, WALL, MARKET_INTERIOR.h),
            pygame.Rect(MARKET_INTERIOR.right, MARKET_INTERIOR.top, WALL, MARKET_INTERIOR.h),
            pygame.Rect(MARKET_INTERIOR.left - WALL, MARKET_INTERIOR.top - WALL,
                        MARKET_INTERIOR.w + 2 * WALL, WALL),
            pygame.Rect(MARKET_INTERIOR.left - WALL, MARKET_INTERIOR.bottom,
                        MARKET_INTERIOR.w + 2 * WALL, WALL),
        ):
            self.entities.append(Entity().add(Transform(r.x, r.y)).add(Collider(r.w, r.h)))

        # one solid stall per unlocked supplier, laid out in a grid (up to 4/row).
        self.stalls: list[Entity] = []
        cols, size = 4, 64
        cell = MARKET_INTERIOR.w // cols
        for i, sid in enumerate(self.unlocked):
            cx = MARKET_INTERIOR.left + cell * (i % cols) + cell // 2
            cy = MARKET_INTERIOR.top + 80 + (i // cols) * 140
            stall = (
                Entity()
                .add(Transform(cx - size // 2, cy - size // 2))
                .add(Collider(size, size))
                .add(Stall(sid))
                .add(Sprite(content.asset_path(self.suppliers[sid]["sprite"])))
            )
            self.stalls.append(stall)
            self.entities.append(stall)

        # non-solid exit pad at the bottom: walk onto it + E to leave for the kitchen.
        ew, eh = 70, 26
        self.exit = (
            Entity()
            .add(Transform(MARKET_INTERIOR.centerx - ew // 2, MARKET_INTERIOR.bottom - eh - 8))
            .add(Collider(ew, eh, solid=False))
        )
        self.entities.append(self.exit)

    # ---- proximity ----
    def _nearest_stall(self):
        px, py = _center(self.player)
        best, bestd = None, INTERACT_RANGE
        for s in self.stalls:
            sx, sy = _center(s)
            d = math.hypot(sx - px, sy - py)
            if d < bestd:
                best, bestd = s, d
        return best

    def _near_exit(self) -> bool:
        px, py = _center(self.player)
        ex, ey = _center(self.exit)
        return math.hypot(ex - px, ey - py) < INTERACT_RANGE

    def _interact(self) -> None:
        stall = self._nearest_stall()
        if stall is not None:
            self._open_deal(stall.get(Stall).supplier_id)
        elif self._near_exit():
            from scenes.service_scene import ServiceScene

            self.game.scenes.replace(ServiceScene(self.game, self.run))

    def _say(self, msg: str) -> None:
        self.toast, self.toast_t = msg, 2.6

    # ---- deal (negotiation overlay): data helpers ----
    def _dsupplier(self) -> dict:
        return self.suppliers[self.deal["supplier"]]

    def _dbase(self) -> float:
        return content.ingredients()[self.deal["sel_ing"]]["base_price"]

    # ---- deal: transitions & actions ----
    # Haggling is a natural-language chat with the supplier (negotiation.get_supplier_reaction),
    # not the old numeric offer stepper — the player types what they'd pay and the supplier's
    # LLM-voiced reply comes back with a decision already clamped to a legal price by
    # negotiation.clamp_supplier_offer. `history` is the LLM message list; `chat` is the
    # on-screen transcript (it also carries "system" lines the LLM never sees).
    def _open_deal(self, sid: str) -> None:
        self.deal = {
            "supplier": sid, "mode": "pick", "sel_ing": None,
            "qty": 0, "ask": 0.0, "round": 0,
            "msg": "Pick an ingredient to haggle.",
            "history": [], "chat": [], "input_text": "", "sending": False,
        }

    def _pick_ingredient(self, ing: str) -> None:
        self.deal["sel_ing"] = ing
        self.deal["qty"] = self._dsupplier()["min_order"]
        self._reset_negotiation()
        self.deal["mode"] = "haggle"

    def _reset_negotiation(self) -> None:
        d = self.deal
        d["round"] = 0
        d["ask"] = neg.opening_ask(self._dsupplier(), self._dbase(), d["qty"])
        d["history"] = []
        d["chat"] = [("them", f"They're asking ${d['ask']:.2f}/unit for the {content.ingredients()[d['sel_ing']]['name']}.")]
        d["input_text"] = ""
        d["msg"] = "Type an offer or a case for a better price, then Enter/Send."

    def _adjust_qty(self, delta: int) -> None:
        d = self.deal
        step = max(1, self._dsupplier()["min_order"])
        d["qty"] = max(self._dsupplier()["min_order"], d["qty"] + delta * step)
        self._reset_negotiation()  # new quantity = new terms

    def _send_message(self) -> None:
        d = self.deal
        msg = d["input_text"].strip()
        if not msg or d["sending"]:
            return
        d["chat"].append(("you", msg))
        d["input_text"] = ""
        d["sending"] = True
        try:
            res = neg.get_supplier_reaction(
                self._dsupplier(), self._dbase(), d["qty"], d["ask"], d["round"], d["history"], msg
            )
        except Exception:
            d["chat"].append(("system", "Connection hiccup reaching the supplier — try again, or Accept the standing ask."))
            d["sending"] = False
            return
        d["sending"] = False
        d["history"].append({"role": "user", "content": msg})
        d["history"].append({"role": "assistant", "content": res["reply"]})
        d["chat"].append(("them", res["reply"]))
        if res["decision"] == "accept":
            self._buy(res["price"])
        elif res["decision"] == "counter":
            d["ask"] = res["price"]
            d["round"] += 1
            d["msg"] = f"Their ask is now ${d['ask']:.2f}/unit  (round {d['round'] + 1}/{neg.MAX_ROUNDS})"
        else:  # walk
            d["chat"].append(("system", "They walked away. Adjust the quantity and try again."))
            self._reset_negotiation()

    def _accept_ask(self) -> None:
        self._buy(round(self.deal["ask"], 2))

    def _buy(self, unit_price: float) -> None:
        d = self.deal
        total = round(unit_price * d["qty"], 2)
        if total > self.run.cash:
            d["msg"] = f"Can't afford ${total:.2f} (cash ${self.run.cash:.2f})"
            return
        self.run.cash -= total
        sup = self._dsupplier()
        ing = d["sel_ing"]
        shelf = content.ingredients()[ing]["shelf_life_days"]
        lead = sup["lead_time_days"]
        if lead <= 0:
            sl.add_stock(self.run.inventory, ing, d["qty"], shelf)
            arrive = "in stock now"
        else:
            self.run.pending_deliveries.append(Delivery(ing, d["qty"], lead, shelf))
            arrive = f"arrives in {lead}d"
        name = content.ingredients()[ing]["name"]
        d["msg"] = f"Deal! {d['qty']}x {name} @ ${unit_price:.2f} = ${total:.2f} ({arrive})"
        d["mode"] = "pick"  # back to the shelf to buy more from this stall

    # ---- deal: clickable regions (shared by input + render) ----
    def _deal_close_btn(self) -> pygame.Rect:
        return pygame.Rect(DEAL_BOX.centerx - 80, DEAL_BOX.bottom - 52, 160, 38)

    def _deal_ingredient_cells(self):
        cells, cols = [], 3
        cw = (DEAL_BOX.w - 40) // cols
        for i, ing in enumerate(self._dsupplier()["sells"]):
            rx = DEAL_BOX.x + 20 + (i % cols) * cw
            ry = DEAL_BOX.y + 84 + (i // cols) * 34
            cells.append((pygame.Rect(rx, ry, cw - 8, 28), ing))
        return cells

    def _deal_haggle_buttons(self):
        b = DEAL_BOX
        return {
            "qty-":   pygame.Rect(b.x + 180, b.y + 90, 40, 32),
            "qty+":   pygame.Rect(b.x + 320, b.y + 90, 40, 32),
            "input":  pygame.Rect(b.x + 20, b.bottom - 178, b.w - 40, 32),
            "send":   pygame.Rect(b.x + 20, b.bottom - 136, 150, 36),
            "accept": pygame.Rect(b.x + 190, b.bottom - 136, 170, 36),
            "walk":   pygame.Rect(b.x + 380, b.bottom - 136, 160, 36),
        }

    def _deal_click(self, pos) -> None:
        d = self.deal
        if self._deal_close_btn().collidepoint(pos):
            self.deal = None
            return
        if d["mode"] == "pick":
            for rect, ing in self._deal_ingredient_cells():
                if rect.collidepoint(pos):
                    self._pick_ingredient(ing)
                    return
        else:  # haggle
            b = self._deal_haggle_buttons()
            if b["qty-"].collidepoint(pos):
                self._adjust_qty(-1)
            elif b["qty+"].collidepoint(pos):
                self._adjust_qty(+1)
            elif b["send"].collidepoint(pos):
                self._send_message()
            elif b["accept"].collidepoint(pos):
                self._accept_ask()
            elif b["walk"].collidepoint(pos):
                d["mode"] = "pick"

    # ---- loop ----
    def on_input(self, input_state) -> None:
        self.cur_input = input_state
        if self.deal is not None:
            if ui.mouse_just_clicked(self.prev_input, input_state):
                self._deal_click(input_state.mouse_pos)
            if self.deal is not None and self.deal["mode"] == "haggle":
                self._deal_type(input_state)
            return
        if ui.just_pressed(self.prev_input, input_state, pygame.K_e):
            self.want_interact = True

    def _deal_type(self, input_state) -> None:
        d = self.deal
        if input_state.text_input:
            d["input_text"] = (d["input_text"] + input_state.text_input)[:CHAT_INPUT_MAX]
        if ui.just_pressed(self.prev_input, input_state, pygame.K_BACKSPACE):
            d["input_text"] = d["input_text"][:-1]
        if ui.just_pressed(self.prev_input, input_state, pygame.K_RETURN):
            self._send_message()

    def update(self, dt: float) -> None:
        if self.deal is None:
            if self.cur_input is not None:
                topdown_input_system(self.entities, self.cur_input)
            movement_x_system(self.entities, dt)
            collision_x_system(self.entities)
            movement_y_system(self.entities, dt)
            collision_y_system(self.entities)
            if self.want_interact:
                self._interact()
                self.want_interact = False
        else:  # freeze the player while a deal is open
            self.player.get(Velocity).dx = self.player.get(Velocity).dy = 0.0
        self.toast_t = max(0.0, self.toast_t - dt)

    # ---- render ----
    def render(self, surface: pygame.Surface) -> None:
        surface.fill((28, 30, 24))
        floor = MARKET_INTERIOR.inflate(2 * WALL, 2 * WALL)
        pygame.draw.rect(surface, (60, 58, 44), floor, border_radius=8)
        pygame.draw.rect(surface, (120, 130, 84), floor, width=3, border_radius=8)
        pygame.draw.rect(surface, (74, 78, 58), MARKET_INTERIOR)

        self._draw_stalls(surface)
        self._draw_exit(surface)
        self._draw_player(surface)
        self._draw_prompt(surface)
        self._draw_hud(surface)
        if self.deal is not None:
            self._draw_deal(surface)

    def _draw_stalls(self, surface) -> None:
        a = self.game.assets
        for s in self.stalls:
            sup = self.suppliers[s.get(Stall).supplier_id]
            cx, cy = _center(s)
            c = s.get(Collider)
            img = a.image(content.asset_path(sup["sprite"]))
            surface.blit(pygame.transform.smoothscale(img, (int(c.w), int(c.h))),
                         (int(cx - c.w / 2), int(cy - c.h / 2)))
            ui.text(surface, a, sup["name"], (cx, cy + c.h / 2 + 6), size=13,
                    color=ui.WHITE, center=True)
            ui.text(surface, a, f"lead {sup['lead_time_days']}d  min {sup['min_order']}",
                    (cx, cy + c.h / 2 + 22), size=11, color=ui.DIM, center=True)

    def _draw_exit(self, surface) -> None:
        a = self.game.assets
        t, c = self.exit.get(Transform), self.exit.get(Collider)
        rect = pygame.Rect(int(t.x), int(t.y), int(c.w), int(c.h))
        ui.panel(surface, rect, (40, 60, 44), border=ui.GOOD)
        ui.text(surface, a, "EXIT ▸ Kitchen", rect.center, size=13, color=ui.GOOD, center=True)

    def _draw_player(self, surface) -> None:
        cx, cy = _center(self.player)
        img = self.game.assets.image(self.player.get(Sprite).image_path)
        surface.blit(img, img.get_rect(midbottom=(int(cx), int(cy) + 22)))

    def _draw_prompt(self, surface) -> None:
        if self.deal is not None:
            return
        a = self.game.assets
        stall = self._nearest_stall()
        target = stall if stall is not None else (self.exit if self._near_exit() else None)
        if target is None:
            return
        cx, cy = _center(target)
        pygame.draw.circle(surface, ui.ACCENT, (int(cx), int(cy)), 46, width=2)
        hint = "[E] haggle" if stall is not None else "[E] leave"
        ui.text(surface, a, hint, (cx, cy - 58), size=16, color=ui.ACCENT, center=True)

    def _draw_hud(self, surface) -> None:
        a = self.game.assets
        pygame.draw.rect(surface, (18, 20, 14), (0, 540, config.SCREEN_W, 60))
        ui.text(surface, a, f"SUPPLY MARKET — Day {self.run.day}", (16, 550), size=18)
        ui.text(surface, a, f"${self.run.cash:.2f}", (16, 574), size=16, color=ui.ACCENT)
        ui.text(surface, a, "WASD/arrows move    E haggle at a stall / leave via EXIT",
                (config.SCREEN_W // 2, 12), size=14, color=ui.DIM, center=True)
        if self.toast_t > 0:
            ui.text(surface, a, self.toast, (config.SCREEN_W // 2, 516), size=18,
                    color=ui.ACCENT, center=True)

    # ---- deal overlay ----
    def _draw_deal(self, surface) -> None:
        a = self.game.assets
        mp = pygame.mouse.get_pos()
        overlay = pygame.Surface((config.SCREEN_W, config.SCREEN_H), pygame.SRCALPHA)
        overlay.fill((10, 8, 12, 180))
        surface.blit(overlay, (0, 0))
        ui.panel(surface, DEAL_BOX, ui.PANEL, border=ui.ACCENT)
        sup = self._dsupplier()
        if self.deal["mode"] == "pick":
            self._draw_deal_pick(surface, mp, sup)
        else:
            self._draw_deal_haggle(surface, mp, sup)
        ui.text(surface, a, self.deal["msg"], (DEAL_BOX.centerx, DEAL_BOX.bottom - 86),
                size=14, color=ui.WHITE, center=True)
        ui.button(surface, a, self._deal_close_btn(), "Leave stall", mp, size=16)

    def _draw_deal_pick(self, surface, mp, sup) -> None:
        a = self.game.assets
        ui.text(surface, a, sup["name"], (DEAL_BOX.x + 20, DEAL_BOX.y + 14), size=22, color=ui.ACCENT)
        ui.text(surface, a, "Pick an ingredient to haggle:", (DEAL_BOX.x + 20, DEAL_BOX.y + 46),
                size=14, color=ui.DIM)
        for rect, ing in self._deal_ingredient_cells():
            data = content.ingredients()[ing]
            hov = rect.collidepoint(mp)
            ui.panel(surface, rect, ui.PANEL_HI if hov else ui.PANEL,
                     border=ui.ACCENT if hov else ui.DIM)
            ui.text(surface, a, data["name"], (rect.x + 6, rect.y + 2), size=13)
            have = sl.inv_qty(self.run.inventory, ing)
            fair = neg.fair_unit_price(sup, data["base_price"], sup["min_order"])
            ui.text(surface, a, f"~${fair:.2f}  have {have}", (rect.x + 6, rect.y + 16),
                    size=11, color=ui.DIM)

    def _draw_deal_haggle(self, surface, mp, sup) -> None:
        a = self.game.assets
        d = self.deal
        b = DEAL_BOX
        data = content.ingredients()[d["sel_ing"]]
        title = ui.clipped_text(f"{sup['name']} — {data['name']}", a.font(20), b.w - 40)
        ui.text(surface, a, title, (b.x + 20, b.y + 14), size=20)
        ui.wrapped_text(
            surface, a, sup.get("persona", ""),
            (b.x + 20, b.y + 40, b.w - 40, 42),
            size=12, color=ui.DIM, max_lines=2,
        )

        btns = self._deal_haggle_buttons()
        ui.text(surface, a, "Qty", (b.x + 20, b.y + 96), size=14, color=ui.DIM)
        ui.button(surface, a, btns["qty-"], "-", mp)
        ui.text(surface, a, str(d["qty"]), (b.x + 260, b.y + 106), size=16, color=ui.WHITE, center=True)
        ui.button(surface, a, btns["qty+"], "+", mp)
        status = f"Ask ${d['ask']:.2f}/u   round {d['round'] + 1}/{neg.MAX_ROUNDS}"
        status = ui.clipped_text(status, a.font(14), b.right - (b.x + 380) - 20)
        ui.text(surface, a, status, (b.x + 380, b.y + 96), size=14, color=ui.WARN)

        self._draw_chat_log(surface, a, b)

        ui.panel(surface, btns["input"], ui.PANEL_HI, border=ui.ACCENT)
        shown = d["input_text"] if not d["sending"] else "..."
        shown = ui.clipped_text(shown, a.font(15), btns["input"].w - 16)
        ui.text(surface, a, shown, (btns["input"].x + 8, btns["input"].y + 7), size=15, color=ui.WHITE)

        ui.button(surface, a, btns["send"], "Send" if not d["sending"] else "...", mp, enabled=not d["sending"])
        ui.button(surface, a, btns["accept"], f"Accept ${d['ask']:.2f}", mp, enabled=not d["sending"])
        ui.button(surface, a, btns["walk"], "Back", mp)

    def _draw_chat_log(self, surface, a, b) -> None:
        log_rect = pygame.Rect(b.x + 20, b.y + 130, b.w - 40, b.bottom - 180 - (b.y + 130))
        ui.panel(surface, log_rect, ui.PANEL)
        colors = {"you": ui.ACCENT, "them": ui.WHITE, "system": ui.WARN}
        font = a.font(13)
        line_h = font.get_linesize() + 3
        capacity = max(1, min(CHAT_LOG_MAX_LINES, (log_rect.h - 16) // line_h))
        lines = _chat_log_lines(self.deal["chat"], font, log_rect.w - 20, capacity)
        prev_clip = surface.get_clip()
        surface.set_clip(log_rect)
        y = log_rect.y + 8
        for speaker, line in lines:
            ui.text(surface, a, line, (log_rect.x + 10, y), size=13, color=colors[speaker])
            y += line_h
        surface.set_clip(prev_clip)
