"""Supply phase: walk a city district and haggle at real storefronts.

Stocking the truck reads as walking around the neighbourhood: the world is a
scrolling city block — roads and sidewalks under a follow camera — lined with
big storefronts you approach and press E to haggle at. Suppliers are split into
two districts by their ``kind`` (from ``suppliers.json``): a **Corporate Row**
of oversized chain buildings and a **Local Market** of smaller neighbourhood
shops. Your parked truck sits at the bottom of the block and doubles as the exit
back to the kitchen.

Buildings are drawn much larger than their old stall footprint (corporations
larger still than local shops) and are scaled crisply with nearest-neighbour so
the pixel art stays sharp. Only the base of each building is a solid collider —
the tall upper storeys overlap freely, and everything is painted back-to-front
by its "feet" so walking behind a building looks right.

Haggling itself is a typed chat with the supplier: the player's message and the
running history go to ``negotiation.get_supplier_reaction``, which gets the
LLM's in-character reply and proposed price, then clamps that price to a legal
accept/counter/walk via ``negotiation.clamp_supplier_offer`` before it's ever
treated as real. Per-stall state (quantity, round, chat transcript) lives in
``self.deal``. Movement/collision run in world pixels exactly as ServiceScene's
chef does (the engine systems never knew about the screen); only the render
pass offsets everything by the camera, while the HUD and negotiation overlay
stay in screen space.

Coordinate convention matches ServiceScene: an entity with a Collider has its
Transform at the collider's TOP-LEFT; ``_center()`` converts to a centre point
for distance checks. ``_w2s()`` maps a world point to the screen via the camera.
"""

import math

import pygame

import content
import negotiation as neg
import service_logic as sl
import sourcing_risk as sr
import tilemap as tm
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

# ---- world layout (tiles) ----
TILE = 64
COLS, ROWS = 24, 18  # world = 1536 x 1152, much larger than the 800x600 screen
WORLD_W, WORLD_H = COLS * TILE, ROWS * TILE
WALL = 24
# the walkable city block: a one-tile grass ring frames it, border walls keep
# the chef inside. Kept named MARKET_INTERIOR so the world bounds read clearly.
MARKET_INTERIOR = pygame.Rect(TILE, TILE, (COLS - 2) * TILE, (ROWS - 2) * TILE)

MARKET_SPEED = 230.0
INTERACT_RANGE = 130.0
DEAL_BOX = pygame.Rect(120, 60, 560, 500)  # negotiation overlay panel (screen space)
CHAT_LOG_MAX_LINES = 8  # visible wrapped message lines above the text-entry box
CHAT_INPUT_MAX = 140  # characters

# ---- district placement (world pixels) ----
CORP_SIZE = 192          # corporate buildings: the "large corps"
LOCAL_SIZE = 128         # neighbourhood shops: the "local stores"
CORP_BASE_Y = 430        # y of the corporate buildings' feet
LOCAL_BASE_Y = 838       # y of the local shops' feet
CORP_SPACING = 340
LOCAL_SPACING = 232
TRUCK_W, TRUCK_H = 240, 160
TRUCK_BASE_Y = 1040      # your parked truck sits at the bottom of the block

AVENUE_ROWS = (7, 8, 9)          # horizontal road band between the two districts
STREET_COLS = (5, 12, 18)        # vertical connector streets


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


def _row_xs(n: int, spacing: int) -> list[float]:
    """Centre ``n`` items ``spacing`` apart across the world width."""
    total = (n - 1) * spacing
    start = WORLD_W / 2 - total / 2
    return [start + i * spacing for i in range(n)]


class SupplyScene(GameScene):
    def __init__(self, game, run):
        super().__init__(game, run)
        self.level = content.day(run.day)
        self.unlocked = self.level["unlocked_suppliers"]
        self.suppliers = content.suppliers()
        self.want_interact = False
        self.cur_input = None
        self.deal = None  # active negotiation overlay dict, or None while walking
        self.toast = "Walk the block, press E at a storefront. Head to your truck to leave."
        self.toast_t = 4.0
        self.entities: list[Entity] = []
        self.wall_rects: list[pygame.Rect] = []
        self._scaled: dict[tuple[str, int, int], pygame.Surface] = {}
        self.tilemap = self._build_tilemap()
        self.camera = tm.Camera(config.SCREEN_W, config.SCREEN_H, WORLD_W, WORLD_H)
        self._build_city()
        self.camera.center_on(*_center(self.player))

    # ---- setup ----
    def _build_tilemap(self) -> tm.TileMap:
        """A city block: sidewalk pavement crossed by a horizontal avenue and a
        few vertical streets, framed by a grass ring, with sprinkled grass parks
        for variety. Deterministic so the ground looks identical every run."""
        tiles: list[list[str | None]] = []
        for r in range(ROWS):
            row: list[str | None] = []
            for c in range(COLS):
                if r == 0 or c == 0 or r == ROWS - 1 or c == COLS - 1:
                    row.append("grass")
                elif r in AVENUE_ROWS or c in STREET_COLS:
                    row.append("road")
                elif (r * 5 + c * 3) % 11 == 0:
                    row.append("grass")
                else:
                    row.append("sidewalk")
            tiles.append(row)
        return tm.TileMap(tiles, TILE)

    def _build_city(self) -> None:
        # player chef: same ECS + control setup as ServiceScene, spawned in the
        # open lane below the shops (offset from the truck so E isn't instant).
        self.player = (
            Entity()
            .add(Transform(WORLD_W / 2 - 300, TRUCK_BASE_Y - 60))
            .add(Velocity())
            .add(Collider(40, 40))
            .add(TopDownControlled(MARKET_SPEED))
            .add(Sprite(content.asset_path("assets/images/characters/chef_player.png")))
        )
        self.entities.append(self.player)

        # border walls keep the chef inside the block.
        for r in (
            pygame.Rect(MARKET_INTERIOR.left - WALL, MARKET_INTERIOR.top, WALL, MARKET_INTERIOR.h),
            pygame.Rect(MARKET_INTERIOR.right, MARKET_INTERIOR.top, WALL, MARKET_INTERIOR.h),
            pygame.Rect(MARKET_INTERIOR.left - WALL, MARKET_INTERIOR.top - WALL,
                        MARKET_INTERIOR.w + 2 * WALL, WALL),
            pygame.Rect(MARKET_INTERIOR.left - WALL, MARKET_INTERIOR.bottom,
                        MARKET_INTERIOR.w + 2 * WALL, WALL),
        ):
            self.wall_rects.append(r)
            self.entities.append(Entity().add(Transform(r.x, r.y)).add(Collider(r.w, r.h)))

        # split unlocked suppliers into the two districts by their kind, then lay
        # each district out as a centred row of storefronts.
        corps = [s for s in self.unlocked if self.suppliers[s].get("kind") == "corp"]
        locals_ = [s for s in self.unlocked if self.suppliers[s].get("kind") != "corp"]
        self.stalls: list[Entity] = []
        self._place_row(corps, CORP_SIZE, CORP_BASE_Y, CORP_SPACING)
        self._place_row(locals_, LOCAL_SIZE, LOCAL_BASE_Y, LOCAL_SPACING)

        # the parked truck at the bottom is a non-solid trigger: walk up + E to
        # leave for the kitchen. Only its base blocks nothing; it's a doorway.
        self.exit = (
            Entity()
            .add(Transform(WORLD_W / 2 - TRUCK_W / 2, TRUCK_BASE_Y - 56))
            .add(Collider(TRUCK_W, 56, solid=False))
        )
        self.entities.append(self.exit)

    def _place_row(self, sids: list[str], size: int, base_y: float, spacing: int) -> None:
        """One centred row of building storefronts; the collider is only the
        building's ground base (a wide, short box), so the tall art overlaps."""
        base_h = int(size * 0.5)
        for cx, sid in zip(_row_xs(len(sids), spacing), sids):
            stall = (
                Entity()
                .add(Transform(cx - size / 2, base_y - base_h))
                .add(Collider(size, base_h))
                .add(Stall(sid))
                .add(Sprite(content.asset_path(self.suppliers[sid]["sprite"])))
            )
            self.stalls.append(stall)
            self.entities.append(stall)

    # ---- camera ----
    def _w2s(self, x: float, y: float) -> tuple[int, int]:
        sx, sy = self.camera.world_to_screen(x, y)
        return (int(sx), int(sy))

    def _scaled_image(self, path: str, w: int, h: int) -> pygame.Surface:
        """Crisp nearest-neighbour upscale, cached so we don't rescale per frame."""
        key = (path, w, h)
        if key not in self._scaled:
            self._scaled[key] = pygame.transform.scale(self.game.assets.image(path), (w, h))
        return self._scaled[key]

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

    def _supplier_relationship(self, sid: str | None = None) -> float:
        sid = sid or self.deal["supplier"]
        return self.run.supplier_relationships.get(sid, neg.DEFAULT_SUPPLIER_RELATIONSHIP)

    def _relationship_color(self, score: float):
        if score >= 60:
            return ui.GOOD
        if score >= 40:
            return ui.ACCENT
        if score >= 20:
            return ui.WARN
        return (255, 110, 95)

    def _relationship_text(self, sid: str | None = None) -> str:
        score = self._supplier_relationship(sid)
        return f"Trust {score:.0f}/100 - {neg.supplier_relationship_label(score)}"

    def _draw_relationship_meter(self, surface, rect, sid: str | None = None) -> None:
        score = self._supplier_relationship(sid)
        ui.bar(surface, rect, score / 100.0, color=self._relationship_color(score), back=ui.PANEL_HI)

    def _deal_terms_supplier(self) -> dict:
        return neg.relationship_adjusted_supplier(self._dsupplier(), self._supplier_relationship())

    def _dbase(self) -> float:
        return content.ingredients()[self.deal["sel_ing"]]["base_price"]

    def _record_relationship(self, event: str, unit_price: float | None = None) -> None:
        d = self.deal
        if not d or d.get("relationship_recorded"):
            return
        sid = d["supplier"]
        before = self._supplier_relationship(sid)
        delta = neg.supplier_relationship_delta(event, unit_price, d.get("opening_ask"))
        after = neg.clamp_relationship(before + delta)
        self.run.supplier_relationships[sid] = after
        d["relationship_recorded"] = True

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
            "hidden_quality": None, "hint": None, "opening_ask": 0.0,
            "lead_time_days": 0,
            "relationship_recorded": False,
            # per-ingredient record of a walk-away earlier THIS store visit (see
            # _reengagement_line/_reengagement_note) — cleared per-ingredient on
            # a successful purchase, wiped entirely on leaving the store since
            # _open_deal rebuilds this dict from scratch.
            "visit_history": {},
        }

    def _pick_ingredient(self, ing: str) -> None:
        d = self.deal
        d["sel_ing"] = ing
        d["qty"] = self._dsupplier()["min_order"]
        # Hidden per-lot condition, rolled once per (day, supplier, ingredient) so it's
        # stable for this visit — off-season stock and less-reliable suppliers bias it
        # lower, but it's never shown to the player directly (see sourcing_risk.py).
        # `hint` is the one thing that IS shown: a rule-based, truthful nudge to probe,
        # not a claim about how this particular lot turned out.
        ing_data = content.ingredients()[ing]
        level_season = self.level.get("season")
        off_season = sr.is_off_season(ing_data, level_season)
        d["hidden_quality"] = sr.hidden_quality(
            ing, self._dsupplier()["name"], self.run.day, self.run.seed, off_season,
            self._dsupplier()["reliability"],
        )
        d["hint"] = sr.season_hint(ing_data["name"], ing_data, level_season)
        self._reset_negotiation()
        d["mode"] = "haggle"

    def _reengagement_line(self, prior: dict) -> str:
        """Canned acknowledgment shown the instant the deal reopens (before any
        real reply, so no network round-trip) — its wording is picked from trust
        score so it still reads as personality, not a generic template."""
        score = self._supplier_relationship()
        if prior["event"] == "walk_away":  # the player was the one who ditched
            if score < 30:
                return "Back again? Don't waste my time twice — my price hasn't moved."
            if score < 60:
                return "Oh, you're back. Same price as before, just so we're clear."
            return "Back so soon? Alright, let's pick up where we left off."
        if score < 30:  # the supplier was the one who walked
            return "I told you I was done at that price. Something changed?"
        return "Figured you might come back around. My price stands."

    def _reengagement_note(self, prior: dict) -> str:
        """Injected as a system-role turn in the LLM history (never shown in the
        chat log) so the supplier's next REAL reply is voiced with the right
        annoyance/wariness, not just the canned reopening line above."""
        if prior["event"] == "walk_away":
            who = "The buyer walked away from you"
            tone = "a little annoyed or guarded that they ditched the negotiation before"
        else:
            who = "You walked away from the buyer"
            tone = "firm that your position hasn't changed since you walked"
        return (
            f"{who} earlier in this same visit, with no deal, after your price had "
            f"reached ${prior['ask']:.2f}/unit (round {prior['round'] + 1}). They're now "
            f"back to negotiate this same item again. Let that inform your tone — {tone} — "
            f"but you're still willing to deal if they make it worth your while."
        )

    def _reset_negotiation(self) -> None:
        d = self.deal
        d["round"] = 0
        d["ask"] = neg.opening_ask(self._deal_terms_supplier(), self._dbase(), d["qty"])
        d["opening_ask"] = d["ask"]
        d["lead_time_days"] = self._dsupplier()["lead_time_days"]
        d["history"] = []
        d["chat"] = [("them", f"They're asking ${d['ask']:.2f}/unit for the {content.ingredients()[d['sel_ing']]['name']}.")]
        prior = d.get("visit_history", {}).get(d["sel_ing"])
        if prior:
            d["chat"].append(("them", self._reengagement_line(prior)))
            d["history"].append({"role": "system", "content": self._reengagement_note(prior)})
        if d.get("hint"):
            d["chat"].append(("system", d["hint"]))
        d["input_text"] = ""
        d["relationship_recorded"] = False
        d["msg"] = "Type an offer or a case for a better price, then Enter/Send."

    def _adjust_qty(self, delta: int) -> None:
        d = self.deal
        step = max(1, self._dsupplier()["min_order"])
        d["qty"] = max(self._dsupplier()["min_order"], d["qty"] + delta * step)
        self._reset_negotiation()  # new quantity = new terms

    def _apply_qty_offer_in_message(self, msg: str) -> None:
        """A player can bump the order size mid-chat ("I'll take 60lb instead"),
        not just via the qty stepper — recompute the qty-dependent ask in place
        (same bulk-discount math as _adjust_qty) so the LLM negotiates against
        the real order size instead of narrating a quantity that never actually
        changes anything. Round count and chat history are left alone (unlike
        _reset_negotiation) so this can't be abused to reset the supplier's
        patience by re-typing a quantity every message."""
        d = self.deal
        new_qty = neg.extract_qty_offer(msg)
        min_qty = self._dsupplier()["min_order"]
        if new_qty is None or new_qty < min_qty or new_qty == d["qty"]:
            return
        d["qty"] = new_qty
        d["ask"] = neg.opening_ask(self._deal_terms_supplier(), self._dbase(), d["qty"])
        d["opening_ask"] = d["ask"]
        d["chat"].append((
            "system",
            f"Order size updated to {d['qty']} units — their ask is now ${d['ask']:.2f}/unit.",
        ))

    def _send_message(self) -> None:
        d = self.deal
        msg = d["input_text"].strip()
        if not msg or d["sending"]:
            return
        d["chat"].append(("you", msg))
        d["input_text"] = ""
        self._apply_qty_offer_in_message(msg)
        d["sending"] = True
        try:
            res = neg.get_supplier_reaction(
                self._deal_terms_supplier(), self._dbase(), d["qty"], d["ask"], d["round"], d["history"], msg,
                hidden_quality=d["hidden_quality"], relationship_score=self._supplier_relationship(),
            )
        except Exception:
            d["chat"].append(("system", "Connection hiccup reaching the supplier — try again, or Accept the standing ask."))
            d["sending"] = False
            return
        d["sending"] = False
        d["history"].append({"role": "user", "content": msg})
        d["history"].append({"role": "assistant", "content": res["reply"]})
        d["chat"].append(("them", res["reply"]))
        new_lead = res.get("lead_time_days")
        if new_lead is not None and new_lead != d["lead_time_days"]:
            d["lead_time_days"] = new_lead
            eta = "in stock now" if new_lead <= 0 else f"{new_lead}d"
            d["chat"].append(("system", f"Delivery timing updated — now arrives {eta}."))
        if res["decision"] == "accept":
            self._buy(res["price"], event="haggle_deal")
        elif res["decision"] == "counter":
            d["ask"] = res["price"]
            d["round"] += 1
            d["msg"] = f"Their ask is now ${d['ask']:.2f}/unit  (round {d['round'] + 1}/{neg.MAX_ROUNDS})"
        else:  # walk
            d["visit_history"][d["sel_ing"]] = {"event": "supplier_walk", "ask": d["ask"], "round": d["round"]}
            self._record_relationship("supplier_walk")
            d["chat"].append(("system", "They walked away. Adjust the quantity and try again."))
            self._reset_negotiation()

    def _accept_ask(self) -> None:
        self._buy(round(self.deal["ask"], 2), event="paid_ask")

    def _buy(self, unit_price: float, event: str = "haggle_deal") -> None:
        d = self.deal
        total = round(unit_price * d["qty"], 2)
        if total > self.run.cash:
            d["msg"] = f"Can't afford ${total:.2f} (cash ${self.run.cash:.2f})"
            return
        self._record_relationship(event, unit_price)
        self.run.cash -= total
        sup = self._dsupplier()
        ing = d["sel_ing"]
        # The hidden per-lot condition never touches price — only shows up here, as a
        # shortened shelf life the player only discovers once it's already spoiling.
        # That's the payoff for skipping the probe when `hint` warned something was off.
        shelf = content.ingredients()[ing]["shelf_life_days"]
        shelf = max(1, round(shelf * sr.quality_shelf_multiplier(d["hidden_quality"])))
        # A faster (or slower) lead time can be talked into during the chat — see
        # negotiation.clamp_lead_time_days — so honor whatever was last negotiated
        # rather than always falling back to the supplier's listed default.
        lead = d.get("lead_time_days", sup["lead_time_days"])
        if lead <= 0:
            sl.add_stock(self.run.inventory, ing, d["qty"], shelf)
            arrive = "in stock now"
        else:
            self.run.pending_deliveries.append(Delivery(ing, d["qty"], lead, shelf))
            arrive = f"arrives in {lead}d"
        name = content.ingredients()[ing]["name"]
        d["msg"] = f"Deal! {d['qty']}x {name} @ ${unit_price:.2f} = ${total:.2f} ({arrive})"
        d["visit_history"].pop(ing, None)  # deal closed — a past walk-away no longer applies
        d["mode"] = "pick"  # back to the shelf to buy more from this store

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
            if d["mode"] == "haggle":
                self._record_relationship("walk_away")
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
                d["visit_history"][d["sel_ing"]] = {"event": "walk_away", "ask": d["ask"], "round": d["round"]}
                self._record_relationship("walk_away")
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
        self.camera.center_on(*_center(self.player))
        self.toast_t = max(0.0, self.toast_t - dt)

    # ---- render ----
    def render(self, surface: pygame.Surface) -> None:
        surface.fill((26, 30, 24))
        tm.draw_tilemap(surface, self.tilemap, self.camera, self._tile_image)
        self._draw_district_labels(surface)
        self._draw_world_objects(surface)
        self._draw_prompt(surface)
        self._draw_hud(surface)
        if self.deal is not None:
            self._draw_deal(surface)

    def _tile_image(self, key: str):
        return self.game.assets.image(content.asset_path(f"assets/images/tiles/{key}.png"))

    def _draw_district_labels(self, surface) -> None:
        a = self.game.assets
        for text, y in (
            ("CORPORATE ROW — big chains", CORP_BASE_Y - CORP_SIZE - 26),
            ("LOCAL MARKET — neighbourhood shops", LOCAL_BASE_Y - LOCAL_SIZE - 22),
        ):
            sx, sy = self._w2s(WORLD_W / 2, y)
            ui.text(surface, a, text, (sx, sy), size=16, color=ui.DIM, center=True)

    def _draw_world_objects(self, surface) -> None:
        """Paint stalls, the truck and the chef back-to-front by their feet so
        the chef is occluded when walking behind a tall building."""
        drawables: list[tuple[float, callable]] = []
        for s in self.stalls:
            t, c = s.get(Transform), s.get(Collider)
            drawables.append((t.y + c.h, lambda surf, s=s: self._draw_stall(surf, s)))
        drawables.append((TRUCK_BASE_Y, self._draw_truck))
        pt, pc = self.player.get(Transform), self.player.get(Collider)
        drawables.append((pt.y + pc.h, self._draw_player))
        for _, draw in sorted(drawables, key=lambda d: d[0]):
            draw(surface)

    def _draw_stall(self, surface, s) -> None:
        a = self.game.assets
        sup = self.suppliers[s.get(Stall).supplier_id]
        t, c = s.get(Transform), s.get(Collider)
        size = int(c.w)
        cx = t.x + c.w / 2
        base_y = t.y + c.h
        bx, by = self._w2s(cx, base_y)
        # soft ground shadow so the building reads as standing on the street
        shadow = pygame.Surface((size, size // 4), pygame.SRCALPHA)
        pygame.draw.ellipse(shadow, (0, 0, 0, 70), shadow.get_rect())
        surface.blit(shadow, (bx - size // 2, by - size // 8))
        img = self._scaled_image(content.asset_path(sup["sprite"]), size, size)
        surface.blit(img, img.get_rect(midbottom=(bx, by)))
        is_corp = sup.get("kind") == "corp"
        badge = "CORP" if is_corp else "LOCAL"
        ui.text(surface, a, sup["name"], (bx, by + 8), size=15, color=ui.WHITE, center=True)
        ui.text(surface, a, f"{badge}   lead {sup['lead_time_days']}d   min {sup['min_order']}",
                (bx, by + 26), size=12, color=ui.ACCENT if is_corp else ui.DIM, center=True)
        sid = s.get(Stall).supplier_id
        rel = self._supplier_relationship(sid)
        ui.text(surface, a, self._relationship_text(sid), (bx, by + 42),
                size=11, color=self._relationship_color(rel), center=True)
        self._draw_relationship_meter(surface, pygame.Rect(bx - 45, by + 54, 90, 6), sid)

    def _draw_truck(self, surface) -> None:
        a = self.game.assets
        sprite = content.trucks()[self.run.truck_id]["sprite"]
        bx, by = self._w2s(WORLD_W / 2, TRUCK_BASE_Y)
        shadow = pygame.Surface((TRUCK_W, 32), pygame.SRCALPHA)
        pygame.draw.ellipse(shadow, (0, 0, 0, 80), shadow.get_rect())
        surface.blit(shadow, (bx - TRUCK_W // 2, by - 16))
        img = self._scaled_image(content.asset_path(sprite), TRUCK_W, TRUCK_H)
        surface.blit(img, img.get_rect(midbottom=(bx, by)))
        ui.text(surface, a, "YOUR TRUCK — [E] to open shift", (bx, by + 6), size=14,
                color=ui.GOOD, center=True)

    def _draw_player(self, surface) -> None:
        cx, cy = _center(self.player)
        sx, sy = self._w2s(cx, cy)
        img = self.game.assets.image(self.player.get(Sprite).image_path)
        surface.blit(img, img.get_rect(midbottom=(sx, sy + 22)))

    def _draw_prompt(self, surface) -> None:
        if self.deal is not None:
            return
        a = self.game.assets
        stall = self._nearest_stall()
        target = stall if stall is not None else (self.exit if self._near_exit() else None)
        if target is None:
            return
        cx, cy = _center(target)
        sx, sy = self._w2s(cx, cy)
        pygame.draw.circle(surface, ui.ACCENT, (sx, sy), 52, width=3)
        hint = "[E] haggle" if stall is not None else "[E] leave"
        ui.text(surface, a, hint, (sx, sy - 66), size=18, color=ui.ACCENT, center=True)

    def _draw_hud(self, surface) -> None:
        a = self.game.assets
        pygame.draw.rect(surface, (18, 20, 14), (0, 540, config.SCREEN_W, 60))
        ui.text(surface, a, f"SUPPLY RUN — Day {self.run.day}", (16, 550), size=18)
        ui.text(surface, a, f"${self.run.cash:.2f}", (16, 574), size=16, color=ui.ACCENT)
        ui.text(surface, a, "WASD / arrows to walk the block     E haggle / open your truck",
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
        ui.button(surface, a, self._deal_close_btn(), "Leave store", mp, size=16)

    def _draw_deal_pick(self, surface, mp, sup) -> None:
        a = self.game.assets
        is_corp = sup.get("kind") == "corp"
        kind = "LARGE CORP" if is_corp else "LOCAL STORE"
        ui.text(surface, a, sup["name"], (DEAL_BOX.x + 20, DEAL_BOX.y + 14), size=22, color=ui.ACCENT)
        ui.text(surface, a, kind, (DEAL_BOX.right - 20, DEAL_BOX.y + 20), size=13,
                color=ui.ACCENT if is_corp else ui.GOOD, center=True)
        rel = self._supplier_relationship()
        ui.text(surface, a, self._relationship_text(), (DEAL_BOX.x + 20, DEAL_BOX.y + 42),
                size=13, color=self._relationship_color(rel))
        self._draw_relationship_meter(surface, pygame.Rect(DEAL_BOX.x + 220, DEAL_BOX.y + 44, 120, 8))
        ui.text(surface, a, "Pick an ingredient to haggle:", (DEAL_BOX.x + 20, DEAL_BOX.y + 60),
                size=14, color=ui.DIM)
        level_season = self.level.get("season")
        for rect, ing in self._deal_ingredient_cells():
            data = content.ingredients()[ing]
            hov = rect.collidepoint(mp)
            off_season = sr.is_off_season(data, level_season)
            ui.panel(surface, rect, ui.PANEL_HI if hov else ui.PANEL,
                     border=ui.WARN if off_season else (ui.ACCENT if hov else ui.DIM))
            label = f"{data['name']}  ⚠" if off_season else data["name"]
            ui.text(surface, a, label, (rect.x + 6, rect.y + 2), size=13,
                    color=ui.WARN if off_season else ui.WHITE)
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
        rel = self._supplier_relationship()
        ui.text(surface, a, self._relationship_text(), (b.right - 20, b.y + 20),
                size=12, color=self._relationship_color(rel), center=True)
        self._draw_relationship_meter(surface, pygame.Rect(b.right - 120, b.y + 30, 100, 6))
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
        eta = "now" if d["lead_time_days"] <= 0 else f"{d['lead_time_days']}d"
        status = f"Ask ${d['ask']:.2f}/u   round {d['round'] + 1}/{neg.MAX_ROUNDS}   ETA {eta}"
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
