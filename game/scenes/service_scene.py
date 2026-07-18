"""The rush: walk the chef between stations, cook orders, serve customers.

Reuses the engine's movement/collision chain top-down (no gravity): the chef is
TopDownControlled; walls and stations are solid statics; customers are non-solid
movers steered by MoveTarget. Cooking/patience run as pure systems; spawning and
station interaction are scene-owned because they need level + inventory data.

Coordinate convention (matches the engine): an entity with a Collider has its
Transform at the collider's TOP-LEFT. `_center()` converts to a centre point for
distance checks and centred sprite blits. Customers carry no collider, so their
Transform is used directly as a centre point.

Customer/order flow: several customers can be queued at once, each showing a
face-down "?" ticket. The chef must visit the register to *take* a waiting
customer's order (revealing their ticket) before it becomes fillable — this is
what lets multiple customers queue up with real orders to work through, rather
than the kitchen already knowing what everyone wants. Once two or more taken
orders want the same recipe, gathering for one batches in every matching order
(up to MAX_BATCH, limited by stock) into a single cook — one trip to the
stations and one grill timer produces several plated dishes at once.
"""

import json
import math
import random
import threading
from collections import Counter

import pygame

import ambient_street
import content
import negotiation as neg
import service_logic as sl
import traffic
import ui
from engine import config
from engine.components import (
    Carry,
    Collider,
    Customer,
    Facing,
    MoveTarget,
    Sprite,
    Station,
    TopDownControlled,
    Transform,
    Velocity,
)
from engine.entity import Entity
from engine.systems import (
    collision_x_system,
    collision_y_system,
    cooking_system,
    facing_system,
    move_target_system,
    movement_x_system,
    movement_y_system,
    patience_system,
    topdown_input_system,
)
from scenes.base import GameScene

# ---- gameplay feel constants (global tuning, not per-entity balance) ----
COOK_TIME_SCALE = 0.15  # recipe prep_time_s is realistic; scale down for playability
CHEF_SPEED = 300.0
INTERACT_RANGE = 90.0
MAX_BATCH = 3  # most portions of one recipe a single gather-and-cook pass can produce
INTERIOR = pygame.Rect(222, 82, 556, 332)  # walkable truck interior (top-left origin)
WALL = 22
CDEPTH = 72  # depth of the built-in counters that line the truck walls
QUEUE_X = 150  # customers queue on the sidewalk to the LEFT of the service window
QUEUE_FRONT_Y = 290  # the front of the queue stops around the screen's halfway mark
PASSERBY_X = 60  # far-left kerb column the decorative passersby stroll along
CUSTOMER_SPEED = 100.0  # walk-up / walk-off pace on the kerb
TRUCK_IMAGE = "assets/images/truck.png"  # painted kitchen interior backdrop
HAGGLE_TIME_SCALE = 0.1  # the rush crawls at 1/10 speed while haggling at the window
HAGGLE_INPUT_MAX = 140   # characters accepted in the haggle chat input box
HAGGLE_BOX = pygame.Rect(160, 70, 480, 430)  # register haggle chat overlay panel (screen space)

# ---- render palette (visual only; never affects gameplay/collision) ----
C_BG = (22, 20, 26)          # letterbox behind everything
C_ASPHALT = (48, 46, 55)     # road the truck is parked on
C_SIDEWALK = (70, 68, 77)    # slab the queue stands on
C_CURB_HI = (94, 92, 102)
C_CURB_LO = (38, 36, 44)
C_TRUCK_BODY = (60, 46, 42)  # warm painted truck shell
C_TRUCK_TRIM = (150, 110, 70)
C_TRUCK_BEVEL = (86, 66, 56)
C_RIVET = (120, 92, 66)
C_FLOOR_A = (98, 76, 62)     # kitchen floor checker
C_FLOOR_B = (88, 68, 56)
C_STEEL = (150, 156, 164)    # brushed stainless counter top
C_STEEL_HI = (182, 188, 196)
C_STEEL_LO = (96, 100, 108)  # counter cabinet / edge
C_AWNING_A = (198, 78, 70)   # order-window awning stripes
C_AWNING_B = (232, 224, 210)
C_RACK = (40, 36, 40)        # hanging pot rack / ticket rail ironwork
C_RACK_HI = (92, 86, 88)
C_TICKET = (232, 224, 202)   # blank order-chit paper on the ticket rail
C_TICKET_LO = (150, 130, 90)
HINT_ICON_SIZE = 26  # floating silhouette hints above stations (world-space)
CLOSE_GRACE_S = 6.0  # bounded real-time cleanup after the displayed closing time
STATION_SIZE = 48  # default square zone dropped for a new/placed station

# Stations carry no sprite art any more — each kind is read purely by the colour
# of its glow indicator, so the palette below IS the station legend. Order also
# fixes the editor's number-key mapping (1=grill, 2=fridge, ... 5=register).
STATION_KINDS = ("grill", "fridge", "pantry", "produce", "register")
STATION_GLOW = {
    "grill": (255, 150, 60),     # warm fire orange
    "fridge": (90, 170, 240),    # cold-chain blue
    "pantry": (210, 160, 90),    # dry-goods gold-brown
    "produce": (120, 200, 110),  # fresh green
    "register": (240, 190, 90),  # money gold
}
STATION_FLASH_S = 0.6  # how long a station stays lit after the chef interacts with it


def _center(e: Entity) -> tuple[float, float]:
    t, c = e.get(Transform), e.get(Collider)
    if c:
        return (t.x + c.w / 2, t.y + c.h / 2)
    return (t.x, t.y)


def _rect_from(d: dict) -> pygame.Rect:
    return pygame.Rect(d["x"], d["y"], d["w"], d["h"])


class ServiceScene(GameScene):
    def __init__(self, game, run):
        super().__init__(game, run)
        self.level = content.day(run.day)
        self.truck = content.trucks()[run.truck_id]
        self.makeable = content.recipes_for_cuisine(self.truck["cuisine"])
        self.rng = random.Random(run.seed + run.day)
        self.elapsed = 0.0
        self.shift_len = traffic.real_shift_seconds(run.work_duration_min)
        self.want_interact = False
        self.cur_input = None
        self.haggle = None  # active register price negotiation, or None
        self.toast = ""
        self.toast_t = 0.0
        self._inv_icons: dict[str, pygame.Surface] = {}
        self._dish_icons: dict[str, pygame.Surface] = {}
        self._station_flash: dict[int, float] = {}  # id(station) -> seconds of lit glow left
        self._station_glow_cache: dict[tuple, pygame.Surface] = {}

        # ---- collider editor (dev tool, toggled with L) ----
        self.editing = False
        self._layout: list[dict] = []  # [{"label": str, "entity": Entity}] — walls/counters
        self._edit_sel: int | None = None
        self._edit_drag: dict | None = None
        self._edit_msg = ("drag: new wall · 1-5: place/retag station "
                          "· drag body: move · drag corner: resize · DEL delete · S save")
        self._hint_icons: dict[str, pygame.Surface] = {}
        self._active_events: list[dict] = []
        self._notified_event_ids: set[str] = set()
        self.event_notice = ""
        self.event_notice_t = 0.0

        run.today = {"revenue": 0.0, "tips": 0.0, "served": 0, "lost": 0}

        # the parked curb decides who shows up (its district's crowd) and how many
        # (foot traffic walking past it) — see traffic.spot_location
        traffic.ensure_shift_history(run)
        self.location = traffic.spot_location(run)

        self._prestock_if_empty()
        self.entities: list[Entity] = []
        self._build_room()

        graph = traffic.load_graph()
        profile = traffic.shift_flow_profile(
            run.traffic_history, graph, run.park_pos, run.day,
            run.work_start_min, run.work_duration_min,
        )
        self._spawns = sl.build_spawn_schedule(
            profile, self.location, self.rng, run.work_duration_min,
            self.shift_len, self.level["walkups_per_hour"],
        )
        # Customers arrive from below and the front of the queue stops around the
        # screen's halfway mark, in front of the window; the rest trail downward
        # (back toward where they came in), all kept above y=600 so the leaving
        # logic can tell a queued customer from a served one.
        self._queue_slots = [(QUEUE_X, QUEUE_FRONT_Y + i * 40) for i in range(8)]
        walk_lanes = ambient_street.service_lanes(
            config.SCREEN_H,
            walk_x=PASSERBY_X,  # passersby stroll along the far-left kerb
        )
        self.street_life = ambient_street.StreetLife(
            walk_lanes,
            seed=run.seed + run.day + 91,
            max_passers=ambient_street.passer_count(14, self.location),
        )
        self._refresh_event_status()

    # ---- setup ----
    def _prestock_if_empty(self) -> None:
        """Emergency safety net: if the player bought nothing at all in the supply
        phase (no stock and nothing in transit), give a little so the rush isn't
        empty. A player who shopped — even for lead-time deliveries — gets none."""
        if self.run.inventory or self.run.pending_deliveries:
            return
        needed = {ing for r in self.makeable.values() for ing in r["ingredients"]}
        for ing in needed:
            shelf = content.ingredients()[ing]["shelf_life_days"]
            sl.add_stock(self.run.inventory, ing, 20, shelf)

    def _build_room(self) -> None:
        self.chef = (
            Entity()
            .add(Transform(INTERIOR.centerx - 20, INTERIOR.bottom - 80))
            .add(Velocity())
            .add(Facing())
            .add(Collider(40, 40))
            .add(TopDownControlled(CHEF_SPEED))
            .add(Carry())
            .add(Sprite(content.asset_path("assets/images/characters/pixel people/person013.png")))
        )
        self.entities.append(self.chef)

        # Walls and the built-in counters (service window down the LEFT wall
        # facing the queue, a cook line across the top, a prep line down the
        # right) are solid, invisible collision boxes seated under the painted
        # truck art — the chef works *in front of* them, never through them,
        # and each station is a feature seated into a counter's work surface,
        # so the kitchen reads as one continuous space. Their geometry comes
        # from content/service_layout.json if the in-truck collider editor
        # (press L) has ever saved one; otherwise it's computed from the
        # INTERIOR/WALL/CDEPTH constants below.
        layout = content.service_layout()
        if layout:
            wall_rects = [_rect_from(w) for w in layout["walls"]]
            top = _rect_from(layout["counters"]["top"])
            right = _rect_from(layout["counters"]["right"])
            window = _rect_from(layout["counters"]["window"])
        else:
            wall_rects = [
                pygame.Rect(INTERIOR.left - WALL, INTERIOR.top, WALL, INTERIOR.h),
                pygame.Rect(INTERIOR.right, INTERIOR.top, WALL, INTERIOR.h),
                pygame.Rect(INTERIOR.left - WALL, INTERIOR.top - WALL, INTERIOR.w + 2 * WALL, WALL),
                pygame.Rect(INTERIOR.left - WALL, INTERIOR.bottom, INTERIOR.w + 2 * WALL, WALL),
            ]
            window = pygame.Rect(INTERIOR.left, INTERIOR.top + CDEPTH, CDEPTH, INTERIOR.h - CDEPTH)
            top = pygame.Rect(INTERIOR.left + CDEPTH, INTERIOR.top, INTERIOR.w - CDEPTH, CDEPTH)
            right = pygame.Rect(INTERIOR.right - CDEPTH, INTERIOR.top + CDEPTH, CDEPTH, INTERIOR.h - CDEPTH)

        for i, r in enumerate(wall_rects, start=1):
            self._add_layout_rect(r, f"wall {i}")
        self._add_layout_rect(top, "counter: top")
        self._add_layout_rect(right, "counter: right")
        self._add_layout_rect(window, "counter: window")
        self.counters = [top, right, window]

        # Stations are zones, not sprites: their positions come from the saved
        # layout's "stations" list if the in-truck editor (press L) has ever put
        # one there; otherwise they fall back to the built-in cook/prep/window
        # arrangement. Either way each is a solid collider tagged with a kind,
        # and is drawn only as a coloured glow (see _draw_station_indicators).
        self.stations: list[Entity] = []
        stations_data = layout.get("stations") if layout else None
        if stations_data:
            for s in stations_data:
                self._add_station(_rect_from(s), s["kind"])
        else:
            self._add_default_stations(top, right, window)
        self.register = next(
            (st for st in self.stations if st.get(Station).kind == "register"), None)

    def _zone_rect(self, cx: float, cy: float, size: int = STATION_SIZE) -> pygame.Rect:
        return pygame.Rect(int(cx - size / 2), int(cy - size / 2), size, size)

    def _add_default_stations(self, top, right, window) -> None:
        """Built-in kitchen layout used until the editor saves a custom one:
        grills spread across the top counter (cook line), fridge/pantry/produce
        down the right counter (prep line), and the register in the window."""
        n = self.truck.get("cook_stations", 2)
        zone_l, zone_r = top.left + 24, right.left - 24
        for i in range(n):
            gx = zone_l + (zone_r - zone_l) * (i + 0.5) / n
            self._add_station(self._zone_rect(gx, top.centery), "grill")
        for i, kind in enumerate(("fridge", "pantry", "produce")):
            cy = right.top + right.height * (i + 0.5) / 3
            self._add_station(self._zone_rect(right.centerx, cy), kind)
        self._add_station(self._zone_rect(window.centerx, window.centery), "register")

    def _add_layout_rect(self, r: pygame.Rect, label: str, required: bool = True) -> Entity:
        """A solid, invisible collider (a wall or built-in counter) — also
        registered in self._layout so the collider editor can show, drag,
        resize, or (if not `required`) delete it. The 4 walls + 3 named
        counters are `required`: deleting one would either open a hole in the
        room or break the save format (which expects top/right/window), so
        the editor only lets those be moved/resized, not removed."""
        e = Entity().add(Transform(r.x, r.y)).add(Collider(r.w, r.h))
        self.entities.append(e)
        typ = "counter" if label.startswith("counter:") else "wall"
        self._layout.append({"label": label, "entity": e, "required": required,
                             "type": typ, "kind": None})
        return e

    def _add_station(self, rect: pygame.Rect, kind: str) -> Entity:
        """Register a station zone: a non-solid collider (the chef can walk
        over it — it only marks the zone for the editor and _nearest_station)
        tagged with a kind (which also fixes the ingredient categories it
        stocks). No sprite — it reads on screen only as a coloured glow —
        and it joins self._layout so the editor can move/resize/retag/delete
        it like any other rect."""
        st = (
            Entity()
            .add(Transform(rect.x, rect.y))
            .add(Collider(rect.w, rect.h, solid=False))
            .add(Station(kind, categories=sl.STATION_CATEGORIES.get(kind, ())))
        )
        self.stations.append(st)
        self.entities.append(st)
        self._layout.append({"label": f"station: {kind}", "entity": st,
                             "required": False, "type": "station", "kind": kind})
        return st

    # ---- customers ----
    def _customers(self):
        return [e for e in self.entities if e.get(Customer)]

    def _spawn_customer(self, archetype: str) -> None:
        taken = {(round(c.get(MoveTarget).x), round(c.get(MoveTarget).y))
                 for c in self._customers()
                 if c.get(Customer).state in ("approaching", "waiting", "ordered")}
        slot = next((s for s in self._queue_slots if s not in taken), self._queue_slots[-1])

        data = content.customers()[archetype]
        order = self.rng.choice(list(self.makeable.keys()))
        c = (
            Entity()
            .add(Transform(QUEUE_X, config.SCREEN_H + 40))
            .add(Velocity())
            .add(Facing())
            .add(MoveTarget(slot[0], slot[1], speed=CUSTOMER_SPEED))
            .add(Customer(
                archetype=archetype,
                patience_max=float(data["patience_s"]),
                patience_left=float(data["patience_s"]),
                budget=data["budget"],
                tip_rate=data["tip_rate"],
                preferred_cuisine=data["preferred_cuisine"],
                order_recipe=order,
            ))
            .add(Sprite(content.asset_path(data["sprite"])))
        )
        self.entities.append(c)

    def _recipes_in_progress(self) -> list[str]:
        prog = [st.get(Station).recipe_id for st in self.stations if st.get(Station).recipe_id]
        carry = self.chef.get(Carry)
        prog.extend(carry.items)
        if carry.order:  # an order in hand (gathering/ready) isn't up for grabs again
            prog.append(carry.order)
        return prog

    # ---- interaction ----
    def _nearest_station(self):
        cx, cy = _center(self.chef)
        best, bestd = None, INTERACT_RANGE
        for st in self.stations:
            sx, sy = _center(st)
            d = ((sx - cx) ** 2 + (sy - cy) ** 2) ** 0.5
            if d < bestd:
                best, bestd = st, d
        return best

    def _interact(self) -> None:
        st_ent = self._nearest_station()
        if not st_ent:
            return
        self._station_flash[id(st_ent)] = STATION_FLASH_S
        st = st_ent.get(Station)
        carry = self.chef.get(Carry)
        if st.kind == "grill":
            if st.recipe_id and st.prep_left <= 0.0 and not carry.items:
                carry.items = [st.recipe_id] * st.batch_qty
                name = self.makeable[st.recipe_id]["name"]
                qty = f"{st.batch_qty}x " if st.batch_qty > 1 else ""
                self._say(f"Plated {qty}{name}")
                st.recipe_id = None
                st.batch_qty = 1
            elif st.recipe_id is None and not carry.items and carry.order:
                if sl.is_fully_gathered(self.makeable[carry.order], carry.gathered):
                    self._start_cook(st)
                else:
                    self._say("Still missing ingredients")
        elif st.kind in ("fridge", "pantry", "produce"):
            self._gather(st)
        elif st.kind == "register":
            if carry.items:
                self._open_register(carry)
            else:
                self._take_order()

    def _gather(self, st: Station) -> None:
        """Pick up this station's share of a batch's ingredients. Assigns the chef
        an order (batching every taken order for the same recipe, up to MAX_BATCH)
        on first touch, then spends (FEFO) the ingredients this station stocks,
        scaled by the batch size. Ingredients leave inventory the moment they're
        gathered."""
        carry = self.chef.get(Carry)
        if carry.items:
            self._say("Hands full — serve those dishes first")
            return
        if carry.order is None:
            ordered = [c.get(Customer).order_recipe for c in self._customers()
                       if c.get(Customer).state == "ordered"]
            picked = sl.choose_batch(
                ordered, self._recipes_in_progress(), self.run.inventory, self.makeable, MAX_BATCH
            )
            if picked is None:
                self._say("No fillable order / out of stock")
                return
            carry.order, carry.order_qty = picked
            carry.gathered = set()
        r = self.makeable[carry.order]
        category_of = {ing: content.ingredients()[ing]["category"] for ing in r["ingredients"]}
        ings = sl.station_ingredients(r, carry.gathered, st.categories, category_of)
        if not ings:
            self._say(f"Nothing here for {r['name']}")
            return
        for ing in ings:
            if sl.deduct_one(self.run.inventory, ing, r["ingredients"][ing] * carry.order_qty):
                carry.gathered.add(ing)
        grabbed = ", ".join(content.ingredients()[i]["name"] for i in ings)
        qty = f" x{carry.order_qty}" if carry.order_qty > 1 else ""
        self._say(f"Grabbed {grabbed}{qty}")

    def _start_cook(self, st: Station) -> None:
        """Cook the batch the chef has finished gathering. Ingredients were already
        spent during gathering, so this only starts the timer and frees the chef —
        cook time doesn't scale with batch size, which is the whole point of
        batching several orders of the same dish together."""
        carry = self.chef.get(Carry)
        r = self.makeable[carry.order]
        st.recipe_id = carry.order
        st.batch_qty = carry.order_qty
        st.prep_left = r["prep_time_s"] * COOK_TIME_SCALE
        qty = f"{carry.order_qty}x " if carry.order_qty > 1 else ""
        self._say(f"Cooking {qty}{r['name']}")
        carry.order = None
        carry.order_qty = 1
        carry.gathered = set()

    # ---- shopping list (which station holds each still-needed ingredient) ----
    def _station_of(self, ing: str) -> str:
        cat = content.ingredients()[ing]["category"]
        for station, cats in sl.STATION_CATEGORIES.items():
            if cat in cats:
                return station
        return "?"

    def _take_order(self) -> None:
        """Take the order of the customer most at risk of leaving among those
        still waiting to order — the register step that reveals a queued
        customer's ticket and makes their dish fillable. Several customers can
        be queued up at once with their order not yet taken."""
        candidates = [c for c in self._customers() if c.get(Customer).state == "waiting"]
        if not candidates:
            self._say("No one waiting to order")
            return
        c = min(candidates, key=lambda c: c.get(Customer).patience_left)
        cust = c.get(Customer)
        cust.state = "ordered"
        name = content.customers()[cust.archetype]["name"]
        dish = self.makeable[cust.order_recipe]["name"]
        self._say(f"Order taken: {dish} for {name}")

    def _open_register(self, carry: Carry) -> None:
        """Start haggling price with a matching customer whose order has been
        taken — a typed chat, the same as the supply phase but flipped: the
        player pitches an asking price and the LLM-voiced customer replies. The
        rush keeps running underneath (slowed to 1/10 speed while the overlay is
        open) — the customer's own patience is the clock, other customers wait."""
        dish = carry.items[0]
        for c in self._customers():
            cust = c.get(Customer)
            if cust.state == "ordered" and cust.order_recipe == dish:
                list_price = round(self.makeable[dish]["sell_price"], 2)
                r = self.makeable[dish]
                self.haggle = {
                    "cust": c, "recipe": dish, "list": list_price, "offer": list_price,
                    "round": 0, "history": [], "input_text": "", "sending": False,
                    "pending_msg": "", "result": None, "last_decision": None,
                    "chat": [("them", f"I'll take the {r['name']}. What do I owe you?")],
                    "msg": "Pitch a price, then Enter/Send — or Accept to sell at their offer.",
                }
                return
        self._say("Nobody here ordered that")

    def _complete_sale(self, c: Entity, price: float) -> None:
        cust = c.get(Customer)
        money = sl.sale_total(self.makeable[cust.order_recipe], cust.tip_rate, agreed_price=price)
        self.run.cash += money["total"]
        self.run.today["revenue"] += money["base"]
        self.run.today["tips"] += money["tip"]
        self.run.today["served"] += 1
        self.run.reputation = min(5.0, self.run.reputation + 0.02)
        cust.state = "leaving"
        mt = c.get(MoveTarget)
        mt.x, mt.y, mt.arrived = QUEUE_X, 640, False
        self.chef.get(Carry).items.remove(cust.order_recipe)
        self.haggle = None
        self._say(f"Sold for ${money['total']:.2f}!  (${money['base']:.2f} + ${money['tip']:.2f} tip)")

    # ---- register haggle overlay (typed LLM chat; mirror of SupplyScene) ----
    def _haggle_buttons(self):
        b = HAGGLE_BOX
        return {
            "input":  pygame.Rect(b.x + 20, b.bottom - 150, b.w - 40, 32),
            "send":   pygame.Rect(b.x + 20, b.bottom - 108, 140, 36),
            "accept": pygame.Rect(b.x + 180, b.bottom - 108, 170, 36),
            "back":   pygame.Rect(b.x + 370, b.bottom - 108, 90, 36),
        }

    def _haggle_click(self, pos) -> None:
        h = self.haggle
        b = self._haggle_buttons()
        if b["back"].collidepoint(pos):  # bail out even while a reply is pending
            self.haggle = None
            return
        if h["sending"]:
            return
        if b["send"].collidepoint(pos):
            self._haggle_send()
        elif b["accept"].collidepoint(pos):
            self._complete_sale(h["cust"], h["offer"])

    def _haggle_type(self, input_state) -> None:
        h = self.haggle
        if input_state.text_input:
            h["input_text"] = (h["input_text"] + input_state.text_input)[:HAGGLE_INPUT_MAX]
        if ui.just_pressed(self.prev_input, input_state, pygame.K_BACKSPACE):
            h["input_text"] = h["input_text"][:-1]
        if ui.just_pressed(self.prev_input, input_state, pygame.K_RETURN):
            self._haggle_send()

    def _haggle_send(self) -> None:
        """Fire off the player's pitch on a background thread so the rush keeps
        ticking (at 1/10 speed) instead of hard-blocking on the network call.
        The reply is picked up and applied on the main thread by _haggle_poll()."""
        h = self.haggle
        msg = h["input_text"].strip()
        if not msg or h["sending"]:
            return
        h["chat"].append(("you", msg))
        h["input_text"] = ""
        h["pending_msg"] = msg
        h["result"] = None
        h["sending"] = True
        cust = h["cust"].get(Customer)
        frac = cust.patience_left / cust.patience_max
        args = (
            content.customers()[cust.archetype], self.makeable[h["recipe"]]["name"],
            h["list"], cust.budget, frac, h["round"], list(h["history"]), msg,
        )

        def worker(target=h, call_args=args):
            try:
                target["result"] = ("ok", neg.get_customer_reaction(*call_args))
            except Exception:
                target["result"] = ("err", None)

        threading.Thread(target=worker, daemon=True).start()

    def _haggle_poll(self) -> None:
        """Fold a finished background reply into the live haggle on the main
        thread. No-op until the worker has posted a result."""
        h = self.haggle
        if not h or not h["sending"] or h["result"] is None:
            return
        status, res = h["result"]
        h["result"] = None
        h["sending"] = False
        if status == "err":
            h["chat"].append(("system", "They didn't catch that — try again, or Accept their offer."))
            return
        cust = h["cust"].get(Customer)
        h["history"].append({"role": "user", "content": h["pending_msg"]})
        h["history"].append({"role": "assistant", "content": res["reply"]})
        h["chat"].append(("them", res["reply"]))
        h["last_decision"] = res["decision"]
        if res["decision"] == "accept":
            self._complete_sale(h["cust"], res["price"])
        elif res["decision"] == "counter":
            h["offer"] = res["price"]
            h["round"] += 1
            h["msg"] = f"They'll pay ${h['offer']:.2f}  (round {h['round'] + 1}/{neg.CUSTOMER_MAX_ROUNDS})"
        else:  # leave
            self.run.reputation = max(0.0, self.run.reputation - 0.05)
            self._say(f"{content.customers()[cust.archetype]['name']} balked at the price!")
            self.haggle = None

    def _haggle_mood(self) -> tuple[str, tuple[int, int, int]]:
        """A read on how the customer feels right now, so the player can tell
        when they're getting annoyed before they walk. Driven by their reaction
        to the last pitch and their remaining patience/rounds."""
        h = self.haggle
        cust = h["cust"].get(Customer)
        frac = cust.patience_left / cust.patience_max
        rounds_left = neg.CUSTOMER_MAX_ROUNDS - h["round"]
        last = h["last_decision"]
        if last == "accept":
            return ("Happy", ui.GOOD)
        if frac < 0.25 or rounds_left <= 1:
            return ("Fed up", ui.BAD)
        if last == "counter":
            return ("Unconvinced", ui.WARN)
        if frac < 0.5:
            return ("Impatient", ui.WARN)
        return ("Listening", ui.DIM)

    def _say(self, msg: str) -> None:
        self.toast, self.toast_t = msg, 2.2

    # ---- collider editor (dev tool: press L to fix wall/counter geometry
    # that doesn't line up with the painted truck art, by eye, on the real
    # scene) ----
    def _rect_of(self, e: Entity) -> pygame.Rect:
        t, c = e.get(Transform), e.get(Collider)
        return pygame.Rect(int(t.x), int(t.y), int(c.w), int(c.h))

    def _layout_at(self, pos) -> int | None:
        for i in reversed(range(len(self._layout))):
            if self._rect_of(self._layout[i]["entity"]).collidepoint(pos):
                return i
        return None

    def _resize_handle(self, rect: pygame.Rect) -> pygame.Rect:
        return pygame.Rect(rect.right - 8, rect.bottom - 8, 16, 16)

    def _edit_input(self, cur) -> None:
        prev = self.prev_input
        if ui.just_pressed(prev, cur, pygame.K_DELETE) or ui.just_pressed(prev, cur, pygame.K_BACKSPACE):
            if self._edit_sel is not None:
                if self._layout[self._edit_sel]["required"]:
                    self._edit_msg = "can't delete a built-in wall/counter — drag it instead"
                else:
                    removed = self._layout.pop(self._edit_sel)
                    self.entities.remove(removed["entity"])
                    if removed["entity"] in self.stations:
                        self.stations.remove(removed["entity"])
                    self._edit_sel = None
                    self._edit_msg = f"deleted {removed['label']}"
            return
        if ui.just_pressed(prev, cur, pygame.K_s):
            self._save_layout()
            return
        for i, key in enumerate((pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4, pygame.K_5)):
            if ui.just_pressed(prev, cur, key):
                self._place_or_retag_station(STATION_KINDS[i], cur.mouse_pos)
                return

        left = cur.mouse_pressed[0]
        press = left and not prev.mouse_pressed[0]
        release = (not left) and prev.mouse_pressed[0]
        pos = cur.mouse_pos

        if press:
            if self._edit_sel is not None:
                rect = self._rect_of(self._layout[self._edit_sel]["entity"])
                if self._resize_handle(rect).collidepoint(pos):
                    self._edit_drag = {"mode": "resize", "idx": self._edit_sel}
                    return
            hit = self._layout_at(pos)
            if hit is not None:
                rect = self._rect_of(self._layout[hit]["entity"])
                self._edit_sel = hit
                self._edit_drag = {"mode": "move", "idx": hit,
                                    "offset": (pos[0] - rect.x, pos[1] - rect.y)}
            else:
                self._edit_sel = None
                self._edit_drag = {"mode": "draw", "start": pos}
        elif left and self._edit_drag:
            mode = self._edit_drag["mode"]
            if mode == "move":
                e = self._layout[self._edit_drag["idx"]]["entity"]
                ox, oy = self._edit_drag["offset"]
                t = e.get(Transform)
                t.x, t.y = pos[0] - ox, pos[1] - oy
            elif mode == "resize":
                e = self._layout[self._edit_drag["idx"]]["entity"]
                t, c = e.get(Transform), e.get(Collider)
                c.w = max(8, pos[0] - t.x)
                c.h = max(8, pos[1] - t.y)
            # "draw" only finalizes on release; render() shows a live preview
        elif release and self._edit_drag:
            if self._edit_drag["mode"] == "draw":
                sx, sy = self._edit_drag["start"]
                ex, ey = pos
                x, y, w, h = min(sx, ex), min(sy, ey), abs(ex - sx), abs(ey - sy)
                if w >= 6 and h >= 6:
                    label = f"wall {len(self._layout) + 1}"
                    self._add_layout_rect(pygame.Rect(x, y, w, h), label, required=False)
                    self._edit_sel = len(self._layout) - 1
                    self._edit_msg = f"added {label}  {w}x{h} @ ({x},{y})"
            self._edit_drag = None

    def _place_or_retag_station(self, kind: str, pos) -> None:
        """Number-key action in the editor: if a station is selected, change its
        kind (and the ingredient categories that ride along with it); otherwise
        drop a fresh station zone of that kind at the mouse and select it."""
        sel = self._edit_sel
        if sel is not None and self._layout[sel].get("type") == "station":
            item = self._layout[sel]
            item["kind"] = kind
            item["label"] = f"station: {kind}"
            st = item["entity"].get(Station)
            st.kind = kind
            st.categories = sl.STATION_CATEGORIES.get(kind, ())
            self._edit_msg = f"retagged station -> {kind}"
        else:
            self._add_station(self._zone_rect(pos[0], pos[1]), kind)
            self._edit_sel = len(self._layout) - 1
            self._edit_msg = f"added station: {kind} (drag to move, corner to resize)"

    def _save_layout(self) -> None:
        walls, counters, stations = [], {}, []
        for item in self._layout:
            rect = self._rect_of(item["entity"])
            rec = {"x": rect.x, "y": rect.y, "w": rect.w, "h": rect.h}
            typ = item.get("type")
            if typ == "counter":
                counters[item["label"].split(": ", 1)[1]] = rec
            elif typ == "station":
                stations.append({"kind": item["kind"], **rec})
            else:
                walls.append(rec)
        path = content._CONTENT_DIR / "service_layout.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"walls": walls, "counters": counters, "stations": stations}, f, indent=2)
        content._cache.pop("service_layout", None)
        self._edit_msg = (f"saved {len(walls)} walls + {len(counters)} counters "
                          f"+ {len(stations)} stations to service_layout.json")

    def _draw_layout_editor(self, surface: pygame.Surface) -> None:
        """Overlay every wall/counter collider on top of the (frozen) live
        scene so they can be lined up against the painted truck art by eye:
        translucent fill + outline + label, gold when selected, a resize
        handle on the selected rect, and a live preview while drag-drawing."""
        a = self.game.assets
        for i, item in enumerate(self._layout):
            rect = self._rect_of(item["entity"])
            sel = i == self._edit_sel
            if item.get("type") == "station":
                base = STATION_GLOW.get(item["kind"], ui.WHITE)
            else:
                base = ui.GOOD if item["required"] else ui.BAD
            color = ui.ACCENT if sel else base
            fill = pygame.Surface(rect.size, pygame.SRCALPHA)
            fill.fill((*color, 60))
            surface.blit(fill, rect.topleft)
            pygame.draw.rect(surface, color, rect, width=2)
            ui.text(surface, a, item["label"], (rect.x + 3, rect.y + 1), size=11, color=ui.WHITE)
            if sel:
                pygame.draw.rect(surface, ui.ACCENT, self._resize_handle(rect))

        if self._edit_drag and self._edit_drag["mode"] == "draw":
            sx, sy = self._edit_drag["start"]
            ex, ey = pygame.mouse.get_pos()
            x, y, w, h = min(sx, ex), min(sy, ey), abs(ex - sx), abs(ey - sy)
            pygame.draw.rect(surface, ui.ACCENT, (x, y, w, h), width=2)

        ui.panel(surface, (0, 0, config.SCREEN_W, 24), (16, 18, 24))
        ui.text(surface, a, "ZONE EDITOR  (green = wall/counter, red = custom, coloured = station, "
                "gold = selected · keys 1-5 place/retag stations)",
                (10, 4), size=13, color=ui.ACCENT)
        ui.panel(surface, (0, config.SCREEN_H - 22, config.SCREEN_W, 22), (16, 18, 24))
        ui.text(surface, a, self._edit_msg, (10, config.SCREEN_H - 18), size=12, color=ui.WHITE)

    def _refresh_event_status(self, notify=True) -> None:
        clock_day, clock_min = traffic.shift_clock(
            self.run.day, self.run.work_start_min,
            self.run.work_duration_min, self.elapsed,
        )
        active = traffic.events_active_at(self.run.traffic_history, clock_day, clock_min)
        self._active_events = active
        if not active:
            self.event_notice = ""
            self.event_notice_t = 0.0
            return
        newly_active = [
            event for event in active
            if event.get("id", event.get("label")) not in self._notified_event_ids
        ]
        if notify and newly_active:
            event = newly_active[0]
            self.event_notice = (
                f"{event.get('notify', event.get('label', 'Traffic event'))}  "
                f"{traffic.event_time_label(event)}"
            )
            self.event_notice_t = 6.0
        for event in active:
            self._notified_event_ids.add(event.get("id", event.get("label")))

    # ---- loop ----
    def on_input(self, input_state) -> None:
        self.cur_input = input_state
        if ui.just_pressed(self.prev_input, input_state, pygame.K_l):
            self.editing = not self.editing
            self._edit_sel = None
            self._edit_drag = None
            self._edit_msg = ("drag: new wall · 1-5: place/retag station · drag body: move"
                               " · drag corner: resize · DEL delete · S save · L exit" if self.editing
                               else "layout editor closed")
            return
        if self.editing:
            self._edit_input(input_state)
            return
        if self.haggle:
            if ui.mouse_just_clicked(self.prev_input, input_state):
                self._haggle_click(input_state.mouse_pos)
            if self.haggle:  # a click may have closed the overlay (accept/back/leave)
                self._haggle_type(input_state)
            return
        if ui.just_pressed(self.prev_input, input_state, pygame.K_m):
            from scenes.map_scene import MapViewScene  # live foot-traffic reference
            clock_day, clock_min = traffic.shift_clock(
                self.run.day, self.run.work_start_min,
                self.run.work_duration_min, self.elapsed,
            )
            b = traffic.minute_bucket(clock_min)
            self.game.scenes.push(MapViewScene(self.game, self.run, bucket=b, day=clock_day,
                                               title="LIVE STREET TRAFFIC",
                                               max_bucket=b, live_service=self))
            return
        if ui.just_pressed(self.prev_input, input_state, pygame.K_e):
            self.want_interact = True

    def update(self, dt: float) -> None:
        if self.editing:  # the rush is fully paused while drawing colliders
            return
        # Apply any finished background haggle reply first — it may close the
        # overlay (accept/leave), which lets the rush snap back to full speed.
        if self.haggle:
            self._haggle_poll()
        # While a haggle chat is open the rush keeps running, but crawls at 1/10
        # speed so the queue's patience doesn't drain while the player types.
        sim_dt = dt * HAGGLE_TIME_SCALE if self.haggle else dt
        if self.cur_input is not None and not self.haggle:
            topdown_input_system(self.entities, self.cur_input)
        elif self.haggle:  # freeze the chef while talking price
            self.chef.get(Velocity).dx = self.chef.get(Velocity).dy = 0.0
        move_target_system(self.entities, sim_dt)
        facing_system(self.entities)
        movement_x_system(self.entities, sim_dt)
        collision_x_system(self.entities)
        movement_y_system(self.entities, sim_dt)
        collision_y_system(self.entities)
        patience_system(self.entities, sim_dt)
        cooking_system(self.entities, sim_dt)

        for c in self._customers():
            cust = c.get(Customer)
            mt = c.get(MoveTarget)
            if cust.state == "approaching" and mt.arrived:
                cust.state = "waiting"
            elif cust.state == "leaving" and mt.y < 600:
                # patience_system flagged a timeout (a served customer already has
                # mt.y == 640); count the lost sale exactly once, then walk them off
                self.run.today["lost"] += 1
                self.run.reputation = max(0.0, self.run.reputation - 0.08)
                mt.x, mt.y, mt.arrived = QUEUE_X, 640, False
                self._say(f"{content.customers()[cust.archetype]['name']} left!")

        # if the customer we're haggling with gave up, drop the overlay
        if self.haggle and self.haggle["cust"].get(Customer).state != "ordered":
            self.haggle = None

        if self.want_interact:
            self._interact()
            self.want_interact = False

        self.entities = [e for e in self.entities
                         if not (e.get(Customer) and e.get(Customer).state == "leaving"
                                 and e.get(Transform).y >= 600)]

        if self.elapsed < self.shift_len:
            self._spawn_due()
        self.street_life.update(sim_dt)
        self.elapsed += sim_dt
        self.toast_t = max(0.0, self.toast_t - dt)
        self._station_flash = {k: v - dt for k, v in self._station_flash.items() if v - dt > 0}
        self.event_notice_t = max(0.0, self.event_notice_t - dt)
        self._refresh_event_status()
        if self.elapsed >= self.shift_len:
            if not self._active_customers():
                self._finish_shift()
            elif self.elapsed >= self.shift_len + CLOSE_GRACE_S:
                self._close_remaining_customers()
                self._finish_shift()

    def _finish_shift(self) -> None:
        """Close any live overlay, then replace this service scene with summary."""
        from scenes.day_summary_scene import DaySummaryScene

        stack = self.game.scenes.stack
        while stack and self.game.scenes.current is not self:
            self.game.scenes.pop()
        if stack and self.game.scenes.current is self:
            self.game.scenes.replace(DaySummaryScene(self.game, self.run))

    def _active_customers(self) -> bool:
        return any(c.get(Customer).state != "leaving" for c in self._customers())

    def _close_remaining_customers(self) -> None:
        """Bound post-close cleanup so the frozen closing clock cannot stall."""
        remaining = sum(
            1 for c in self._customers() if c.get(Customer).state != "leaving"
        )
        if remaining:
            self.run.today["lost"] += remaining
            self.run.reputation = max(0.0, self.run.reputation - 0.08 * remaining)
        self.haggle = None
        self.entities = [e for e in self.entities if not e.get(Customer)]

    def _spawn_due(self) -> None:
        while self._spawns and self._spawns[0]["t"] <= self.elapsed:
            self._spawn_customer(self._spawns.pop(0)["customer"])

    # ---- render ----
    def render(self, surface: pygame.Surface) -> None:
        surface.fill(C_BG)
        self._draw_street(surface)
        self._draw_truck_image(surface)
        self._draw_station_indicators(surface)
        self._draw_sprites(surface)
        self._draw_grill_steam(surface)
        self._draw_street_life(surface)
        self._draw_station_state(surface)
        self._draw_customer_tickets(surface)
        self._draw_gather_hints(surface)
        self._draw_hud(surface)
        self._draw_map_hint(surface)
        ui.stock_dock(surface, self.game.assets, ui.STOCK_DOCK, self._inhand_entries(),
                      title="IN HAND")
        if self.haggle:
            self._draw_haggle(surface)
        if self.editing:
            self._draw_layout_editor(surface)

    # ---- scenery (visual only) ----
    def _truck_footprint(self) -> pygame.Rect:
        """Screen rect the painted truck image fills (interior plus its walls)."""
        return INTERIOR.inflate(2 * WALL, 2 * WALL)

    def _draw_street(self, surface) -> None:
        """The kerb the truck is parked at: dark asphalt with a raised sidewalk
        slab down the LEFT that the queue stands on, and a painted curb where the
        sidewalk meets the truck's service side."""
        play = pygame.Rect(0, 0, config.SCREEN_W, 540)
        pygame.draw.rect(surface, C_ASPHALT, play)
        foot = self._truck_footprint()
        walk = pygame.Rect(0, 0, foot.left, 540)
        pygame.draw.rect(surface, C_SIDEWALK, walk)
        pygame.draw.line(surface, C_CURB_LO, (walk.right, 0), (walk.right, 540), 3)
        pygame.draw.line(surface, C_CURB_HI, (walk.right - 3, 0), (walk.right - 3, 540), 1)
        for y in range(48, 540, 96):  # painted expansion joints for texture
            pygame.draw.line(surface, C_CURB_LO, (0, y), (walk.right - 6, y), 1)

    def _draw_truck_image(self, surface) -> None:
        """Blit the painted kitchen-interior art across the whole screen (cached
        at the target size) as the scene backdrop — the chef/station/customer
        positions are anchored to INTERIOR/QUEUE_X and don't move with it."""
        size = (config.SCREEN_W, config.SCREEN_H)
        if not hasattr(self, "_truck_surf"):
            src = self.game.assets.image(content.asset_path(TRUCK_IMAGE))
            self._truck_surf = pygame.transform.smoothscale(src, size)
        surface.blit(self._truck_surf, (0, 0))

    def _draw_street_life(self, surface) -> None:
        for feet_y, x, y, sprite, flip_x in self.street_life.positions():
            self._draw_passerby(surface, int(x), int(y), sprite, flip_x)

    def _draw_passerby(
        self, surface, sx: int, sy: int, sprite: str, flip_x: bool,
    ) -> None:
        self._blit_shadow(surface, sx, sy + 20, 34)
        img = self.game.assets.image(sprite)
        if flip_x:
            img = pygame.transform.flip(img, True, False)
        surface.blit(img, img.get_rect(midbottom=(sx, sy + 22)))

    def _draw_map_hint(self, surface) -> None:
        """Top-right map control plus persistent active-event status."""
        a = self.game.assets
        r = pygame.Rect(config.SCREEN_W - 150, 8, 142, 24)
        border = ui.WARN if self._active_events else ui.DIM
        ui.panel(surface, r, (18, 16, 22), border=border)
        ui.text(surface, a, "[M] Street map", r.center, size=14, color=ui.ACCENT, center=True)
        if not self._active_events:
            return
        pygame.draw.circle(surface, ui.WARN, (r.x + 8, r.centery), 7)
        ui.text(surface, a, str(len(self._active_events)), (r.x + 8, r.centery - 1),
                size=10, color=(18, 16, 22), center=True)
        event = self._active_events[0]
        card = pygame.Rect(config.SCREEN_W - 246, 36, 238, 48)
        ui.panel(surface, card, (18, 16, 22),
                 border=ui.WARN if self.event_notice_t > 0 else ui.DIM)
        label = event.get("label", "Traffic event")
        if len(self._active_events) > 1:
            label += f"  +{len(self._active_events) - 1}"
        ui.text(surface, a, label[:34], (card.x + 8, card.y + 5),
                size=12, color=ui.WARN)
        ui.text(surface, a, traffic.event_time_label(event), (card.x + 8, card.y + 25),
                size=10, color=ui.WHITE)

    def _blit_shadow(self, surface, cx: int, feet_y: int, w: int) -> None:
        """Soft ground ellipse so a standing sprite reads as grounded, not floating."""
        sh = pygame.Surface((w, max(4, w // 3)), pygame.SRCALPHA)
        pygame.draw.ellipse(sh, (0, 0, 0, 80), sh.get_rect())
        surface.blit(sh, (cx - w // 2, feet_y - sh.get_height() // 2))

    def _active_grills(self) -> list[Entity]:
        return [st_ent for st_ent in self.stations
                if st_ent.get(Station).kind == "grill"
                and st_ent.get(Station).recipe_id and st_ent.get(Station).prep_left > 0]

    def _station_running(self, st_ent: Entity) -> bool:
        """A station is "running" when it's actively doing work: a grill with a
        dish still cooking on it. Other kinds have no sustained busy state — they
        flash briefly on interaction instead (see self._station_flash)."""
        st = st_ent.get(Station)
        return st.kind == "grill" and st.recipe_id is not None and st.prep_left > 0

    def _station_glow(self, color: tuple, radius: int) -> pygame.Surface:
        """Cached radial pool of a station's colour — overlapping translucent
        circles that read as soft light when additively blended over the floor."""
        key = (color, radius)
        surf = self._station_glow_cache.get(key)
        if surf is None:
            size = radius * 2
            surf = pygame.Surface((size, size), pygame.SRCALPHA)
            for r, alpha in ((radius, 20), (int(radius * 0.66), 30), (int(radius * 0.36), 42)):
                pygame.draw.circle(surf, (*color, alpha), (radius, radius), r)
            self._station_glow_cache[key] = surf
        return surf

    def _draw_station_indicators(self, surface) -> None:
        """Each station reads only as a coloured glow now — no equipment sprite.
        A faint pool + ring always marks where a zone is (and which kind, by
        colour); it flares up and pulses while the station is running (a grill
        mid-cook) or has just been used by the chef."""
        pulse = 0.5 + 0.5 * math.sin(self.elapsed * 5.0)
        for st_ent in self.stations:
            st = st_ent.get(Station)
            cx, cy = _center(st_ent)
            color = STATION_GLOW.get(st.kind, (200, 200, 200))
            if self._station_running(st_ent):
                intensity = 0.75 + 0.25 * pulse
            else:
                flash = self._station_flash.get(id(st_ent), 0.0) / STATION_FLASH_S
                intensity = 0.3 + 0.6 * min(1.0, flash)
            glow = self._station_glow(color, 46)
            faded = glow.copy()
            faded.set_alpha(int(255 * intensity))
            surface.blit(faded, faded.get_rect(center=(int(cx), int(cy))),
                         special_flags=pygame.BLEND_RGBA_ADD)
            ring = pygame.Surface((56, 56), pygame.SRCALPHA)
            pygame.draw.circle(ring, (*color, int(90 + 120 * intensity)), (28, 28), 22, width=3)
            surface.blit(ring, ring.get_rect(center=(int(cx), int(cy))))

    def _draw_grill_steam(self, surface) -> None:
        """A few rising, fading puffs above any actively cooking grill — a
        deterministic function of elapsed time, so no particle state needs
        to be stored anywhere."""
        for st_ent in self._active_grills():
            cx, cy = _center(st_ent)
            for i in range(3):
                phase = (self.elapsed * 0.6 + i / 3) % 1.0
                px = cx + math.sin(self.elapsed * 2.0 + i * 2.1) * 6
                py = cy - 26 - phase * 34
                r = 5 + int(phase * 6)
                alpha = int(90 * (1 - phase))
                puff = pygame.Surface((r * 2, r * 2), pygame.SRCALPHA)
                pygame.draw.ellipse(puff, (235, 232, 225, alpha), puff.get_rect())
                surface.blit(puff, puff.get_rect(center=(int(px), int(py))))

    def _draw_sprites(self, surface) -> None:
        a = self.game.assets
        for c in self._customers():
            t = c.get(Transform)
            self._blit_shadow(surface, int(t.x), int(t.y) + 20, 34)
            img = a.image(c.get(Sprite).image_path)
            img = pygame.transform.scale(img, (36, 48))
            if c.get(Facing).left:
                img = pygame.transform.flip(img, True, False)
            surface.blit(img, img.get_rect(midbottom=(int(t.x), int(t.y) + 22)))
        cx, cy = _center(self.chef)
        self._blit_shadow(surface, int(cx), int(cy) + 20, 40)
        img = a.image(self.chef.get(Sprite).image_path)
        img = pygame.transform.scale(img, (36, 48))
        if self.chef.get(Facing).left:
            img = pygame.transform.flip(img, True, False)
        surface.blit(img, img.get_rect(midbottom=(int(cx), int(cy) + 22)))

    def _draw_station_state(self, surface) -> None:
        a = self.game.assets
        for st_ent in self.stations:
            st = st_ent.get(Station)
            cx, cy = _center(st_ent)
            if st.kind == "grill" and st.recipe_id:
                # cooking readout sits on the floor just in front of the top counter
                # (drawing it above the grill would clip into the truck ceiling)
                fy = INTERIOR.top + CDEPTH + 16
                r = self.makeable[st.recipe_id]
                if st.prep_left > 0:
                    total = r["prep_time_s"] * COOK_TIME_SCALE
                    ui.bar(surface, (cx - 24, fy, 48, 7), 1 - st.prep_left / total, ui.WARN)
                else:
                    dish = a.image(content.asset_path(r["sprite"]))
                    dish_rect = dish.get_rect(center=(int(cx), fy + 4))
                    bubble = dish_rect.inflate(14, 14)
                    ui.panel(surface, bubble, ui.PANEL, border=ui.GOOD)
                    surface.blit(dish, dish_rect)
                    if st.batch_qty > 1:
                        self._label_chip(surface, f"x{st.batch_qty}", bubble.topright)
        near = self._nearest_station()
        if near:
            nx, ny = _center(near)
            box = pygame.Rect(0, 0, 66, 66)
            box.center = (int(nx), int(ny))
            pygame.draw.rect(surface, ui.ACCENT, box, width=3, border_radius=6)
            cx, cy = _center(self.chef)
            ui.text(surface, a, "[E]", (cx, cy - 66), size=18, color=ui.ACCENT, center=True)

    def _label_chip(self, surface, label: str, center: tuple[int, int], color=ui.DIM) -> None:
        """A tiny ui.panel pill behind a station name so it stays legible over
        the stainless counters and floor checker — same panel/border look as
        the rest of the shared UI (map hint pill, haggle box, buttons)."""
        a = self.game.assets
        img = a.font(13).render(label, True, ui.WHITE)
        rect = img.get_rect(center=center)
        chip = rect.inflate(12, 6)
        ui.panel(surface, chip, ui.PANEL, border=color)
        surface.blit(img, rect)

    def _draw_customer_tickets(self, surface) -> None:
        """A face-down "?" speech bubble for anyone still waiting to have their
        order taken; the real dish appears once it's been taken at the register."""
        a = self.game.assets
        for c in self._customers():
            cust = c.get(Customer)
            if cust.state not in ("waiting", "ordered"):
                continue
            t = c.get(Transform)
            tx, ty = int(t.x), int(t.y) - 78
            bubble = pygame.Rect(tx - 28, ty - 6, 56, 46)
            frac = cust.patience_left / cust.patience_max
            col = ui.GOOD if frac > 0.5 else ui.WARN if frac > 0.25 else ui.BAD
            # speech-bubble tail pointing down at the customer
            pygame.draw.polygon(surface, ui.PANEL,
                                [(tx - 7, bubble.bottom - 2), (tx + 7, bubble.bottom - 2),
                                 (tx, bubble.bottom + 9)])
            ui.panel(surface, bubble, ui.PANEL, border=col)
            if cust.state == "ordered":
                r = self.makeable[cust.order_recipe]
                dish = a.image(content.asset_path(r["sprite"]))
                surface.blit(dish, dish.get_rect(center=(tx, ty + 8)))
            else:
                ui.text(surface, a, "?", (tx, ty + 8), size=22, color=ui.ACCENT, center=True)
            ui.bar(surface, (tx - 22, ty + 28, 44, 5), frac, col)

    def _draw_haggle(self, surface) -> None:
        a = self.game.assets
        h = self.haggle
        b = HAGGLE_BOX
        mp = pygame.mouse.get_pos()
        cust = h["cust"].get(Customer)
        data = content.customers()[cust.archetype]
        r = self.makeable[h["recipe"]]
        overlay = pygame.Surface((config.SCREEN_W, config.SCREEN_H), pygame.SRCALPHA)
        overlay.fill((10, 8, 12, 170))
        surface.blit(overlay, (0, 0))
        ui.panel(surface, b, ui.PANEL, border=ui.ACCENT)

        ui.text(surface, a, data["name"], (b.x + 20, b.y + 14), size=22, color=ui.ACCENT)
        mood_label, mood_color = self._haggle_mood()
        mood_img = a.font(14).render(mood_label, True, mood_color)
        surface.blit(mood_img, mood_img.get_rect(topright=(b.right - 20, b.y + 20)))
        ui.text(surface, a, f"wants {r['name']}", (b.x + 20, b.y + 42), size=14, color=ui.DIM)
        frac = cust.patience_left / cust.patience_max
        ui.text(surface, a,
                f"budget ~${cust.budget:.0f}   tips {int(round(cust.tip_rate * 100))}%   "
                f"patience {int(frac * 100)}%",
                (b.x + 20, b.y + 62), size=13, color=ui.GOOD if frac > 0.4 else ui.BAD)
        money = sl.sale_total(r, cust.tip_rate, agreed_price=h["offer"])
        ui.text(surface, a,
                f"Their offer ${h['offer']:.2f}  +${money['tip']:.2f} tip   "
                f"round {h['round'] + 1}/{neg.CUSTOMER_MAX_ROUNDS}",
                (b.x + 20, b.y + 82), size=13, color=ui.WARN)

        self._draw_haggle_chat(surface, a, b)

        btns = self._haggle_buttons()
        ui.panel(surface, btns["input"], ui.PANEL_HI, border=ui.ACCENT)
        shown = h["input_text"] if not h["sending"] else "..."
        shown = ui.clipped_text(shown, a.font(15), btns["input"].w - 16)
        ui.text(surface, a, shown, (btns["input"].x + 8, btns["input"].y + 7), size=15, color=ui.WHITE)

        ui.button(surface, a, btns["send"], "Send" if not h["sending"] else "...", mp,
                  enabled=not h["sending"])
        ui.button(surface, a, btns["accept"], f"Accept ${money['total']:.2f}", mp,
                  enabled=not h["sending"])
        ui.button(surface, a, btns["back"], "Back", mp)
        ui.text(surface, a, h["msg"], (b.centerx, b.bottom - 60), size=13, color=ui.WHITE, center=True)

    def _draw_haggle_chat(self, surface, a, b) -> None:
        log_rect = pygame.Rect(b.x + 20, b.y + 106, b.w - 40, b.bottom - 160 - (b.y + 106))
        ui.panel(surface, log_rect, ui.PANEL)
        colors = {"you": ui.ACCENT, "them": ui.WHITE, "system": ui.WARN}
        font = a.font(13)
        line_h = font.get_linesize() + 3
        capacity = max(1, (log_rect.h - 16) // line_h)
        lines = ui.chat_log_lines(self.haggle["chat"], font, log_rect.w - 20, capacity)
        prev_clip = surface.get_clip()
        surface.set_clip(log_rect)
        y = log_rect.y + 8
        for speaker, line in lines:
            ui.text(surface, a, line, (log_rect.x + 10, y), size=13, color=colors[speaker])
            y += line_h
        surface.set_clip(prev_clip)

    def _draw_hud(self, surface) -> None:
        a = self.game.assets
        pygame.draw.rect(surface, (18, 14, 18), (0, 540, config.SCREEN_W, 60))
        pygame.draw.line(surface, C_TRUCK_TRIM, (0, 540), (config.SCREEN_W, 540), 2)
        pygame.draw.line(surface, (48, 40, 46), (0, 542), (config.SCREEN_W, 542), 1)
        # column separators keep the three stat groups visually distinct
        for sx in (286, 540):
            pygame.draw.line(surface, (44, 38, 44), (sx, 550), (sx, 592), 1)
        clock_day, clock_min = traffic.shift_clock(
            self.run.day, self.run.work_start_min,
            self.run.work_duration_min, self.elapsed,
        )
        ui.text(surface, a, f"DAY {self.run.day} · {traffic.weekday_label(self.run.day)} · "
                f"{self.location['name']}"
                + (" [RIVAL]" if self.location.get("rival_contested") else "")
                + f" · {self.location.get('demand_multiplier', 1.0):.2f}x",
                (16, 550), size=16)
        if self.elapsed >= self.shift_len:
            grace_left = max(0.0, self.shift_len + CLOSE_GRACE_S - self.elapsed)
            ui.text(surface, a, f"CLOSED · finishing last customers · {grace_left:.1f}s",
                    (16, 574), size=16, color=ui.WARN)
        else:
            ui.text(surface, a, f"{traffic.weekday_label(clock_day)} "
                    f"{traffic.format_clock(clock_min)}", (16, 574), size=16, color=ui.DIM)
        coin = self._coin_icon()
        surface.blit(coin, coin.get_rect(midleft=(302, 562)))
        ui.text(surface, a, f"${self.run.cash:.2f}", (326, 550), size=22, color=ui.ACCENT)
        ui.text(surface, a, f"goal ${self.level['goal_revenue']:.0f}  day ${self.run.today['revenue']:.2f}",
                (302, 578), size=15, color=ui.DIM)
        ui.text(surface, a, f"Served {self.run.today['served']}  Lost {self.run.today['lost']}",
                (560, 550), size=16, color=ui.GOOD)
        carry = self.chef.get(Carry)
        if carry.items:
            name = self.makeable[carry.items[0]]["name"]
            hold = f"{len(carry.items)}x {name}" if len(carry.items) > 1 else name
            hcol = ui.WHITE
        elif carry.order:
            qty = f"{carry.order_qty}x " if carry.order_qty > 1 else ""
            hold, hcol = f"gathering {qty}{self.makeable[carry.order]['name']}", ui.WARN
        else:
            hold, hcol = "-", ui.DIM
        ui.text(surface, a, "Holding: " + hold, (560, 576), size=15, color=hcol)
        if self.toast_t > 0:
            fade = max(0.0, min(1.0, self.toast_t / 0.6))
            tw = a.font(18).render(self.toast, True, ui.ACCENT)
            tr = tw.get_rect(center=(config.SCREEN_W // 2, 522))
            pill = pygame.Surface(tr.inflate(24, 12).size, pygame.SRCALPHA)
            pygame.draw.rect(pill, (18, 14, 20, int(210 * fade)), pill.get_rect(), border_radius=9)
            surface.blit(pill, tr.inflate(24, 12).topleft)
            tw.set_alpha(int(255 * fade))
            surface.blit(tw, tr)
        self._control_pill(surface, "WASD / arrows  move       E  order / cook / serve",
                           (config.SCREEN_W // 2, 16))

    def _coin_icon(self) -> pygame.Surface:
        if not hasattr(self, "_coin_cache"):
            src = self.game.assets.image(content.asset_path("assets/images/ui/coin.png"))
            self._coin_cache = pygame.transform.smoothscale(src, (18, 18))
        return self._coin_cache

    def _inhand_entries(self) -> list[tuple[pygame.Surface, int]]:
        """[(icon, qty)] for the persistent on-hand dock (ui.stock_dock) —
        only what the chef is physically carrying right now: plated dishes
        ready to serve, plus raw ingredients already gathered for the order
        in progress. Never the truck's overall stock (that's SupplyScene's
        dock's job) — a delivery still en route or ingredients still sitting
        in the fridge aren't "in hand"."""
        a = self.game.assets
        carry = self.chef.get(Carry)
        entries: list[tuple[pygame.Surface, int]] = []
        for recipe_id, qty in Counter(carry.items).items():
            if recipe_id not in self._dish_icons:
                src = a.image(content.asset_path(self.makeable[recipe_id]["sprite"]))
                self._dish_icons[recipe_id] = pygame.transform.smoothscale(
                    src, (ui.ICON_SIZE, ui.ICON_SIZE))
            entries.append((self._dish_icons[recipe_id], qty))
        if carry.order:
            ing_data = content.ingredients()
            for ing in sorted(carry.gathered):
                if ing not in self._inv_icons:
                    src = a.image(content.asset_path(ing_data[ing]["sprite"]))
                    self._inv_icons[ing] = pygame.transform.smoothscale(
                        src, (ui.ICON_SIZE, ui.ICON_SIZE))
                entries.append((self._inv_icons[ing], carry.order_qty))
        return entries

    def _draw_gather_hints(self, surface) -> None:
        """Small ui.panel text pills — no icon art — pointing the chef toward
        whatever they need next: the station(s) holding a missing ingredient
        while gathering, any grill once the order's fully gathered, or the
        register once a dish is plated and ready to sell. Only one of these
        applies at a time."""
        carry = self.chef.get(Carry)
        if carry.items:
            for st_ent in self.stations:
                if st_ent.get(Station).kind == "register":
                    self._hint_chip(surface, st_ent, "Serve")
            return
        if not carry.order:
            return
        r = self.makeable[carry.order]
        if sl.is_fully_gathered(r, carry.gathered):
            for st_ent in self.stations:
                if st_ent.get(Station).kind == "grill":
                    self._hint_chip(surface, st_ent, "Cook")
            return
        missing = [ing for ing in r["ingredients"] if ing not in carry.gathered]
        ing_data = content.ingredients()
        label_by_kind: dict[str, str] = {}
        for ing in missing:
            kind = self._station_of(ing)
            label_by_kind.setdefault(kind, ing_data[ing]["name"])
        for st_ent in self.stations:
            label = label_by_kind.get(st_ent.get(Station).kind)
            if label:
                self._hint_chip(surface, st_ent, label)

    def _hint_chip(self, surface, st_ent: Entity, label: str) -> None:
        """A small ui.panel pill gently bobbing just above a station's sprite,
        staying inside the counter it's seated on (clear of the pot rack
        hanging in the wall band above)."""
        cx, cy = _center(st_ent)
        bob = math.sin(self.elapsed * 3.2 + cx * 0.05) * 3
        self._label_chip(surface, label, (int(cx), int(cy - 28 + bob)), color=ui.ACCENT)

    def _control_pill(self, surface, label: str, center: tuple[int, int]) -> None:
        a = self.game.assets
        img = a.font(14).render(label, True, ui.DIM)
        rect = img.get_rect(center=center)
        chip = rect.inflate(24, 10)
        ui.panel(surface, chip, ui.PANEL, border=ui.DIM)
        surface.blit(img, rect)
