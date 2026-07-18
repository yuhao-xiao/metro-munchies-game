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

import math
import random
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
CUSTOMER_SPEED = 100.0  # walk-up / walk-off pace on the kerb
TRUCK_IMAGE = "assets/images/truck.png"  # painted kitchen interior backdrop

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


def _center(e: Entity) -> tuple[float, float]:
    t, c = e.get(Transform), e.get(Collider)
    if c:
        return (t.x + c.w / 2, t.y + c.h / 2)
    return (t.x, t.y)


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
        self._queue_slots = [(QUEUE_X, 140 + i * 46) for i in range(8)]
        walk_lanes = ambient_street.service_lanes(
            config.SCREEN_H,
            walk_x=QUEUE_X - 58,  # passersby stroll just in front of the queue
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

        for r in (
            pygame.Rect(INTERIOR.left - WALL, INTERIOR.top, WALL, INTERIOR.h),
            pygame.Rect(INTERIOR.right, INTERIOR.top, WALL, INTERIOR.h),
            pygame.Rect(INTERIOR.left - WALL, INTERIOR.top - WALL, INTERIOR.w + 2 * WALL, WALL),
            pygame.Rect(INTERIOR.left - WALL, INTERIOR.bottom, INTERIOR.w + 2 * WALL, WALL),
        ):
            self.entities.append(Entity().add(Transform(r.x, r.y)).add(Collider(r.w, r.h)))

        # Built-in counters line the walls: the service window down the LEFT wall
        # (facing the queue on the sidewalk), a cook line across the top, and a
        # prep line down the right. They are solid (the chef works *in front of*
        # them, never through them) and each station is a non-solid feature seated
        # into the counter's work surface, so the kitchen reads as one continuous
        # space instead of icons on the floor.
        window = pygame.Rect(INTERIOR.left, INTERIOR.top + CDEPTH, CDEPTH, INTERIOR.h - CDEPTH)
        top = pygame.Rect(INTERIOR.left + CDEPTH, INTERIOR.top, INTERIOR.w - CDEPTH, CDEPTH)
        right = pygame.Rect(INTERIOR.right - CDEPTH, INTERIOR.top + CDEPTH, CDEPTH, INTERIOR.h - CDEPTH)
        self.counters = [top, right, window]
        for r in self.counters:
            self.entities.append(Entity().add(Transform(r.x, r.y)).add(Collider(r.w, r.h)))

        self.stations: list[Entity] = []

        # cook line: grills spread evenly across the top counter, clear of the
        # right prep line's corner.
        grill_img = content.asset_path("assets/images/equipment/grill.png")
        n = self.truck.get("cook_stations", 2)
        zone_l, zone_r = top.left + 24, right.left - 24
        for i in range(n):
            gx = zone_l + (zone_r - zone_l) * (i + 0.5) / n
            self._add_station(gx, top.centery, "grill", grill_img)

        # prep line: the gather stations run down the right counter. The chef visits
        # these to pick up an order's raw ingredients before it can be cooked.
        fridge_img = content.asset_path("assets/images/equipment/fridge.png")
        prep_img = content.asset_path("assets/images/equipment/prep_table.png")
        for i, kind in enumerate(("fridge", "pantry", "produce")):
            cy = right.top + right.height * (i + 0.5) / 3
            self._add_station(right.centerx, cy, kind, fridge_img if kind == "fridge" else prep_img,
                              categories=sl.STATION_CATEGORIES[kind])

        # service window: the register sits on the left wall, facing the queue.
        self.register = self._add_station(
            window.centerx, window.centery, "register",
            content.asset_path("assets/images/equipment/register.png"))

    def _add_station(self, cx, cy, kind, img, categories=()) -> Entity:
        """Seat a station into a counter: its collider is non-solid (the counter
        does the blocking) and its Transform is placed so `_center` returns
        exactly (cx, cy) for interaction-range and sprite centring."""
        st = (
            Entity()
            .add(Transform(cx - 24, cy - 24))
            .add(Collider(48, 48, solid=False))
            .add(Station(kind, categories=categories))
            .add(Sprite(img))
        )
        self.stations.append(st)
        self.entities.append(st)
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
            .add(Transform(QUEUE_X, -40))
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
        """Start talking price with a matching customer whose order has been
        taken (M4 haggle overlay). The rush keeps running underneath — the
        customer's own patience is the clock, and other customers keep waiting."""
        dish = carry.items[0]
        for c in self._customers():
            cust = c.get(Customer)
            if cust.state == "ordered" and cust.order_recipe == dish:
                list_price = self.makeable[dish]["sell_price"]
                self.haggle = {"cust": c, "price": round(list_price, 2), "list": list_price,
                               "round": 0, "counter": None,
                               "msg": "Set your price, then Propose (or serve at list)."}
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
        self._say(f"Sold for ${money['total']:.2f}!")

    # ---- register haggle overlay ----
    def _haggle_buttons(self):
        return {
            "minus": pygame.Rect(300, 300, 40, 40),
            "plus": pygame.Rect(460, 300, 40, 40),
            "propose": pygame.Rect(300, 360, 200, 40),
            "list": pygame.Rect(300, 410, 95, 36),
            "cancel": pygame.Rect(405, 410, 95, 36),
        }

    def _haggle_click(self, pos) -> None:
        h = self.haggle
        b = self._haggle_buttons()
        if b["minus"].collidepoint(pos):
            h["price"] = max(round(h["list"] * 0.5, 2), round(h["price"] - 0.25, 2))
        elif b["plus"].collidepoint(pos):
            h["price"] = round(h["price"] + 0.25, 2)
        elif b["list"].collidepoint(pos):
            self._complete_sale(h["cust"], h["list"])
        elif b["cancel"].collidepoint(pos):
            self.haggle = None
        elif b["propose"].collidepoint(pos):
            self._haggle_propose()

    def _haggle_propose(self) -> None:
        h = self.haggle
        cust = h["cust"].get(Customer)
        frac = cust.patience_left / cust.patience_max
        res = neg.customer_reaction(h["list"], h["price"], cust.budget, frac, h["round"])
        if res["decision"] == "accept":
            self._complete_sale(h["cust"], res["price"])
        elif res["decision"] == "counter":
            h["counter"] = res["price"]
            h["price"] = res["price"]
            h["round"] += 1
            h["msg"] = f"\"I'll pay ${res['price']:.2f}, no more.\"  Propose to accept."
        else:
            self.run.reputation = max(0.0, self.run.reputation - 0.05)
            self._say(f"{content.customers()[cust.archetype]['name']} balked at the price!")
            self.haggle = None

    def _say(self, msg: str) -> None:
        self.toast, self.toast_t = msg, 2.2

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
        if self.haggle:
            if ui.mouse_just_clicked(self.prev_input, input_state):
                self._haggle_click(input_state.mouse_pos)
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
        if self.cur_input is not None and not self.haggle:
            topdown_input_system(self.entities, self.cur_input)
        elif self.haggle:  # freeze the chef while talking price
            self.chef.get(Velocity).dx = self.chef.get(Velocity).dy = 0.0
        move_target_system(self.entities, dt)
        facing_system(self.entities)
        movement_x_system(self.entities, dt)
        collision_x_system(self.entities)
        movement_y_system(self.entities, dt)
        collision_y_system(self.entities)
        patience_system(self.entities, dt, slowed=self.haggle["cust"] if self.haggle else None)
        cooking_system(self.entities, dt)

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
        self.street_life.update(dt)
        self.elapsed += dt
        self.toast_t = max(0.0, self.toast_t - dt)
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
        self._draw_grill_glow(surface)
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
        """Blit the painted kitchen-interior art into the truck footprint (cached
        at the target size), on a soft drop shadow so it reads as a parked truck
        sitting on the street rather than a flat panel."""
        foot = self._truck_footprint()
        if not hasattr(self, "_truck_surf"):
            src = self.game.assets.image(content.asset_path(TRUCK_IMAGE))
            self._truck_surf = pygame.transform.smoothscale(src, foot.size)
        shadow = foot.inflate(18, 18)
        shadow.move_ip(0, 8)
        shadow_surf = pygame.Surface(shadow.size, pygame.SRCALPHA)
        pygame.draw.rect(shadow_surf, (0, 0, 0, 80), shadow_surf.get_rect(), border_radius=16)
        surface.blit(shadow_surf, shadow.topleft)
        surface.blit(self._truck_surf, foot.topleft)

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

    def _glow_surface(self) -> pygame.Surface:
        """Cheap radial warm-light falloff, built once: a few overlapping
        translucent circles read as a soft pool of light when additively
        blended over the counter."""
        if not hasattr(self, "_glow_cache"):
            size = 96
            surf = pygame.Surface((size, size), pygame.SRCALPHA)
            for radius, alpha in ((46, 18), (32, 26), (18, 34)):
                pygame.draw.circle(surf, (255, 150, 60, alpha), (size // 2, size // 2), radius)
            self._glow_cache = surf
        return self._glow_cache

    def _draw_grill_glow(self, surface) -> None:
        """Warm light pooling under a grill while something's actively
        cooking on it — drawn before sprites so it sits under the equipment."""
        glow = self._glow_surface()
        for st_ent in self._active_grills():
            cx, cy = _center(st_ent)
            surface.blit(glow, glow.get_rect(center=(int(cx), int(cy) + 6)),
                         special_flags=pygame.BLEND_RGBA_ADD)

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
        for st in self.stations:
            cx, cy = _center(st)
            img = a.image(st.get(Sprite).image_path)
            surface.blit(img, img.get_rect(center=(int(cx), int(cy))))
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
                    surface.blit(dish, dish.get_rect(center=(cx, fy + 4)))
                    if st.batch_qty > 1:
                        self._label_chip(surface, f"x{st.batch_qty}", (int(cx) + 26, fy - 8))
        near = self._nearest_station()
        if near:
            nx, ny = _center(near)
            box = pygame.Rect(0, 0, 66, 66)
            box.center = (int(nx), int(ny))
            pygame.draw.rect(surface, ui.ACCENT, box, width=3, border_radius=6)
            cx, cy = _center(self.chef)
            ui.text(surface, a, "[E]", (cx, cy - 66), size=18, color=ui.ACCENT, center=True)

    def _label_chip(self, surface, label: str, center: tuple[int, int]) -> None:
        """A tiny dark pill behind a station name so it stays legible over the
        stainless counters and floor checker."""
        a = self.game.assets
        img = a.font(13).render(label, True, ui.WHITE)
        rect = img.get_rect(center=center)
        chip = rect.inflate(12, 6)
        pill = pygame.Surface(chip.size, pygame.SRCALPHA)
        pygame.draw.rect(pill, (18, 14, 20, 205), pill.get_rect(), border_radius=7)
        surface.blit(pill, chip.topleft)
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
        cust = h["cust"].get(Customer)
        data = content.customers()[cust.archetype]
        overlay = pygame.Surface((config.SCREEN_W, config.SCREEN_H), pygame.SRCALPHA)
        overlay.fill((10, 8, 12, 170))
        surface.blit(overlay, (0, 0))
        box = pygame.Rect(250, 150, 300, 320)
        ui.panel(surface, box, ui.PANEL, border=ui.ACCENT)
        ui.text(surface, a, f"{data['name']}", (box.centerx, 172), size=22, color=ui.ACCENT, center=True)
        r = self.makeable[cust.order_recipe]
        ui.text(surface, a, f"wants {r['name']}  (list ${h['list']:.2f})",
                (box.centerx, 202), size=15, color=ui.DIM, center=True)
        frac = cust.patience_left / cust.patience_max
        ui.text(surface, a, f"budget ~${cust.budget:.0f}   patience {int(frac * 100)}%",
                (box.centerx, 226), size=14,
                color=ui.GOOD if frac > 0.4 else ui.BAD, center=True)

        b = self._haggle_buttons()
        mp = pygame.mouse.get_pos()
        ui.button(surface, a, b["minus"], "-", mp)
        ui.text(surface, a, f"${h['price']:.2f}", (400, 320), size=26, color=ui.ACCENT, center=True)
        ui.button(surface, a, b["plus"], "+", mp)
        ui.button(surface, a, b["propose"], "Propose price", mp)
        ui.button(surface, a, b["list"], "List", mp, size=16)
        ui.button(surface, a, b["cancel"], "Cancel", mp, size=16)
        ui.text(surface, a, h["msg"], (box.centerx, 456), size=13, color=ui.WHITE, center=True)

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
        ui.text(surface, a, f"DAY {self.run.day} · {traffic.weekday_name(self.run.day)}  "
                f"{self.location['name']}"
                + ("  [RIVAL]" if self.location.get("rival_contested") else "")
                + f"  demand {self.location.get('demand_multiplier', 1.0):.2f}x",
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

    def _silhouette_icon(self, key: str, sprite_rel_path: str) -> pygame.Surface:
        """Cached 'ghost' icon (solid silhouette, no text) used for gather
        hints — built once per sprite from the same art as the real icon."""
        if key not in self._hint_icons:
            src = self.game.assets.image(content.asset_path(sprite_rel_path))
            scaled = pygame.transform.smoothscale(src, (HINT_ICON_SIZE, HINT_ICON_SIZE))
            self._hint_icons[key] = ui.silhouette(scaled)
        return self._hint_icons[key]

    def _draw_gather_hints(self, surface) -> None:
        """Floating silhouette icons — no text anywhere — pointing the chef
        toward whatever they need next: the station(s) holding a missing
        ingredient while gathering, any grill once the order's fully
        gathered, or the register once a dish is plated and ready to sell.
        Only one of these applies at a time, mirroring the old text banner's
        mutually exclusive states."""
        carry = self.chef.get(Carry)
        if carry.items:
            icon = self._silhouette_icon(f"d:{carry.items[0]}", self.makeable[carry.items[0]]["sprite"])
            for st_ent in self.stations:
                if st_ent.get(Station).kind == "register":
                    self._float_hint(surface, st_ent, icon)
            return
        if not carry.order:
            return
        r = self.makeable[carry.order]
        if sl.is_fully_gathered(r, carry.gathered):
            icon = self._silhouette_icon(f"d:{carry.order}", r["sprite"])
            for st_ent in self.stations:
                if st_ent.get(Station).kind == "grill":
                    self._float_hint(surface, st_ent, icon)
            return
        missing = [ing for ing in r["ingredients"] if ing not in carry.gathered]
        ing_data = content.ingredients()
        icon_by_kind: dict[str, pygame.Surface] = {}
        for ing in missing:
            kind = self._station_of(ing)
            icon_by_kind.setdefault(kind, self._silhouette_icon(f"i:{ing}", ing_data[ing]["sprite"]))
        for st_ent in self.stations:
            icon = icon_by_kind.get(st_ent.get(Station).kind)
            if icon:
                self._float_hint(surface, st_ent, icon)

    def _float_hint(self, surface, st_ent: Entity, icon: pygame.Surface) -> None:
        """Blit a hint icon gently bobbing just above a station's sprite,
        staying inside the counter it's seated on (clear of the pot rack
        hanging in the wall band above)."""
        cx, cy = _center(st_ent)
        bob = math.sin(self.elapsed * 3.2 + cx * 0.05) * 3
        surface.blit(icon, icon.get_rect(center=(int(cx), int(cy - 28 + bob))))

    def _control_pill(self, surface, label: str, center: tuple[int, int]) -> None:
        a = self.game.assets
        img = a.font(14).render(label, True, ui.DIM)
        rect = img.get_rect(center=center)
        chip = rect.inflate(24, 10)
        pill = pygame.Surface(chip.size, pygame.SRCALPHA)
        pygame.draw.rect(pill, (18, 16, 22, 170), pill.get_rect(), border_radius=9)
        pygame.draw.rect(pill, (*ui.DIM, 90), pill.get_rect(), width=1, border_radius=9)
        surface.blit(pill, chip.topleft)
        surface.blit(img, rect)
