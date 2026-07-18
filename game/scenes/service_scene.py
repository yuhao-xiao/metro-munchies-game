"""The rush: walk the chef between stations, cook orders, serve customers.

Reuses the engine's movement/collision chain top-down (no gravity): the chef is
TopDownControlled; walls and stations are solid statics; customers are non-solid
movers steered by MoveTarget. Cooking/patience run as pure systems; spawning and
station interaction are scene-owned because they need level + inventory data.

Coordinate convention (matches the engine): an entity with a Collider has its
Transform at the collider's TOP-LEFT. `_center()` converts to a centre point for
distance checks and centred sprite blits. Customers carry no collider, so their
Transform is used directly as a centre point.
"""

import random

import pygame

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
INTERIOR = pygame.Rect(60, 90, 680, 320)  # walkable truck interior (top-left origin)
WALL = 22
CDEPTH = 72  # depth of the built-in counters that line the truck walls
QUEUE_Y = 486  # customers wait just below the service window, outside the truck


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
        self._queue_slots = [(660, QUEUE_Y), (588, QUEUE_Y), (516, QUEUE_Y),
                             (444, QUEUE_Y), (372, QUEUE_Y), (300, QUEUE_Y)]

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

        # Built-in counters line the walls: a cook line across the top, a prep line
        # down the left, and the service window at the bottom-right. They are solid
        # (the chef works *in front of* them, never through them) and each station
        # is a non-solid feature seated into the counter's work surface, so the
        # kitchen reads as one continuous space instead of icons on the floor.
        top = pygame.Rect(INTERIOR.left, INTERIOR.top, INTERIOR.w, CDEPTH)
        left = pygame.Rect(INTERIOR.left, INTERIOR.top + CDEPTH, CDEPTH, INTERIOR.h - CDEPTH)
        window = pygame.Rect(INTERIOR.right - 96, INTERIOR.bottom - CDEPTH, 96, CDEPTH)
        self.counters = [top, left, window]
        for r in self.counters:
            self.entities.append(Entity().add(Transform(r.x, r.y)).add(Collider(r.w, r.h)))

        self.stations: list[Entity] = []

        # cook line: grills spread evenly across the top counter, clear of the
        # left prep line's corner.
        grill_img = content.asset_path("assets/images/equipment/grill.png")
        n = self.truck.get("cook_stations", 2)
        zone_l, zone_r = left.right + 24, top.right - 40
        for i in range(n):
            gx = zone_l + (zone_r - zone_l) * (i + 0.5) / n
            self._add_station(gx, top.centery, "grill", grill_img)

        # prep line: the gather stations run down the left counter. The chef visits
        # these to pick up an order's raw ingredients before it can be cooked.
        fridge_img = content.asset_path("assets/images/equipment/fridge.png")
        prep_img = content.asset_path("assets/images/equipment/prep_table.png")
        for i, kind in enumerate(("fridge", "pantry", "produce")):
            cy = left.top + left.height * (i + 0.5) / 3
            self._add_station(left.centerx, cy, kind, fridge_img if kind == "fridge" else prep_img,
                              categories=sl.STATION_CATEGORIES[kind])

        # service window: the register sits at the bottom-right, facing the queue.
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
                 if c.get(Customer).state in ("approaching", "queued", "waiting")}
        slot = next((s for s in self._queue_slots if s not in taken), self._queue_slots[-1])

        data = content.customers()[archetype]
        order = self.rng.choice(list(self.makeable.keys()))
        c = (
            Entity()
            .add(Transform(config.SCREEN_W + 20, QUEUE_Y))
            .add(Velocity())
            .add(Facing())
            .add(MoveTarget(slot[0], slot[1], speed=70.0))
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
        if carry.item:
            prog.append(carry.item)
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
            if st.recipe_id and st.prep_left <= 0.0 and carry.item is None:
                carry.item = st.recipe_id
                st.recipe_id = None
                self._say(f"Plated {self.makeable[carry.item]['name']}")
            elif st.recipe_id is None and carry.item is None and carry.order:
                if sl.is_fully_gathered(self.makeable[carry.order], carry.gathered):
                    self._start_cook(st)
                else:
                    self._say(self._shopping_list_str(carry))
        elif st.kind in ("fridge", "pantry", "produce"):
            self._gather(st)
        elif st.kind == "register" and carry.item:
            self._open_register(carry)

    def _gather(self, st: Station) -> None:
        """Pick up this station's share of an order's ingredients. Assigns the chef
        an order on first touch, then spends (FEFO) the ingredients this station
        stocks. Ingredients leave inventory the moment they're gathered."""
        carry = self.chef.get(Carry)
        if carry.item is not None:
            self._say("Hands full — serve the dish first")
            return
        if carry.order is None:
            waiting = [c.get(Customer).order_recipe for c in self._customers()
                       if c.get(Customer).state == "waiting"]
            order = sl.choose_order(
                waiting, self._recipes_in_progress(), self.run.inventory, self.makeable
            )
            if order is None:
                self._say("No fillable order / out of stock")
                return
            carry.order = order
            carry.gathered = set()
        r = self.makeable[carry.order]
        category_of = {ing: content.ingredients()[ing]["category"] for ing in r["ingredients"]}
        ings = sl.station_ingredients(r, carry.gathered, st.categories, category_of)
        if not ings:
            self._say(f"Nothing here for {r['name']}")
            return
        for ing in ings:
            if sl.deduct_one(self.run.inventory, ing, r["ingredients"][ing]):
                carry.gathered.add(ing)
        grabbed = ", ".join(content.ingredients()[i]["name"] for i in ings)
        self._say(f"Grabbed {grabbed}")

    def _start_cook(self, st: Station) -> None:
        """Cook the order the chef has finished gathering. Ingredients were already
        spent during gathering, so this only starts the timer and frees the chef."""
        carry = self.chef.get(Carry)
        r = self.makeable[carry.order]
        st.recipe_id = carry.order
        st.prep_left = r["prep_time_s"] * COOK_TIME_SCALE
        self._say(f"Cooking {r['name']}")
        carry.order = None
        carry.gathered = set()

    # ---- shopping list (which station holds each still-needed ingredient) ----
    def _station_of(self, ing: str) -> str:
        cat = content.ingredients()[ing]["category"]
        for station, cats in sl.STATION_CATEGORIES.items():
            if cat in cats:
                return station
        return "?"

    def _shopping_list_str(self, carry: Carry) -> str:
        r = self.makeable[carry.order]
        remaining = [ing for ing in r["ingredients"] if ing not in carry.gathered]
        parts = ", ".join(
            f"{content.ingredients()[ing]['name']} ({self._station_of(ing).upper()})"
            for ing in remaining
        )
        return f"{r['name']} — need: {parts}"

    def _open_register(self, carry: Carry) -> None:
        """Start talking price with the matching customer (M4 haggle overlay).
        The rush keeps running underneath — the customer's own patience is the
        clock, and other customers keep waiting."""
        for c in self._customers():
            cust = c.get(Customer)
            if cust.state == "waiting" and cust.order_recipe == carry.item:
                list_price = self.makeable[carry.item]["sell_price"]
                self.haggle = {"cust": c, "price": round(list_price, 2), "list": list_price,
                               "round": 0, "counter": None,
                               "msg": "Set your price, then Propose (or serve at list)."}
                return
        self._say("Nobody ordered that")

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
        mt.x, mt.y, mt.arrived = -60, QUEUE_Y, False
        self.chef.get(Carry).item = None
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
        patience_system(self.entities, dt)
        cooking_system(self.entities, dt)

        for c in self._customers():
            cust = c.get(Customer)
            mt = c.get(MoveTarget)
            if cust.state == "approaching" and mt.arrived:
                cust.state = "waiting"
            elif cust.state == "leaving" and mt.x > -50:
                # patience_system flagged a timeout (a served customer already has
                # mt.x == -60); count the lost sale exactly once, then walk them off
                self.run.today["lost"] += 1
                self.run.reputation = max(0.0, self.run.reputation - 0.08)
                mt.x, mt.y, mt.arrived = -60, QUEUE_Y, False
                self._say(f"{content.customers()[cust.archetype]['name']} left!")

        # if the customer we're haggling with gave up, drop the overlay
        if self.haggle and self.haggle["cust"].get(Customer).state != "waiting":
            self.haggle = None

        if self.want_interact:
            self._interact()
            self.want_interact = False

        self.entities = [e for e in self.entities
                         if not (e.get(Customer) and e.get(Customer).state == "leaving"
                                 and e.get(Transform).x <= -50)]

        self._spawn_due()
        self.elapsed += dt
        self.toast_t = max(0.0, self.toast_t - dt)
        if self.elapsed >= self.shift_len and not self._active_customers():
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

    def _spawn_due(self) -> None:
        while self._spawns and self._spawns[0]["t"] <= self.elapsed:
            self._spawn_customer(self._spawns.pop(0)["customer"])

    # ---- render ----
    def render(self, surface: pygame.Surface) -> None:
        surface.fill((30, 26, 30))
        pygame.draw.rect(surface, (54, 52, 58), (0, QUEUE_Y - 46, config.SCREEN_W, 200))
        floor = INTERIOR.inflate(2 * WALL, 2 * WALL)
        pygame.draw.rect(surface, (70, 52, 44), floor, border_radius=8)
        pygame.draw.rect(surface, (150, 110, 70), floor, width=3, border_radius=8)
        pygame.draw.rect(surface, (92, 70, 58), INTERIOR)

        self._draw_counters(surface)
        self._draw_sprites(surface)
        self._draw_station_state(surface)
        self._draw_customer_tickets(surface)
        self._draw_shopping_list(surface)
        self._draw_hud(surface)
        self._draw_map_hint(surface)
        if self.haggle:
            self._draw_haggle(surface)

    def _draw_map_hint(self, surface) -> None:
        """Top-right reminder that the live street map is a key press away."""
        a = self.game.assets
        r = pygame.Rect(config.SCREEN_W - 150, 8, 142, 24)
        ui.panel(surface, r, (18, 16, 22), border=ui.DIM)
        ui.text(surface, a, "[M] Street map", r.center, size=14, color=ui.ACCENT, center=True)

    def _draw_shopping_list(self, surface) -> None:
        """Top banner telling the player which station holds each ingredient the
        current order still needs (or that it's ready to cook)."""
        carry = self.chef.get(Carry)
        if not carry.order:
            return
        a = self.game.assets
        r = self.makeable[carry.order]
        if sl.is_fully_gathered(r, carry.gathered):
            ui.text(surface, a, f"{r['name']} — ready! Go to a grill",
                    (config.SCREEN_W // 2, 44), size=16, color=ui.GOOD, center=True)
        else:
            ui.text(surface, a, self._shopping_list_str(carry),
                    (config.SCREEN_W // 2, 44), size=16, color=ui.ACCENT, center=True)

    def _draw_counters(self, surface) -> None:
        """The stainless work surfaces the stations are built into. Drawn over the
        floor and under the station sprites so equipment reads as seated on them."""
        for r in self.counters:
            pygame.draw.rect(surface, (108, 112, 120), r)          # counter body
            pygame.draw.rect(surface, (150, 156, 164), r.inflate(-10, -10))  # brushed top
            pygame.draw.rect(surface, (78, 82, 90), r, width=3)    # metal edge

    def _draw_sprites(self, surface) -> None:
        a = self.game.assets
        for c in self._customers():
            t = c.get(Transform)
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
        img = a.image(self.chef.get(Sprite).image_path)
        img = pygame.transform.scale(img, (36, 48))
        if self.chef.get(Facing).left:
            img = pygame.transform.flip(img, True, False)
        surface.blit(img, img.get_rect(midbottom=(int(cx), int(cy) + 22)))

    def _draw_station_state(self, surface) -> None:
        a = self.game.assets
        labels = {"grill": "GRILL", "register": "WINDOW", "fridge": "FRIDGE",
                  "pantry": "PANTRY", "produce": "PRODUCE"}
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
            ui.text(surface, a, labels[st.kind], (cx, cy + 30), size=13, color=ui.DIM, center=True)
        near = self._nearest_station()
        if near:
            nx, ny = _center(near)
            box = pygame.Rect(0, 0, 66, 66)
            box.center = (int(nx), int(ny))
            pygame.draw.rect(surface, ui.ACCENT, box, width=3, border_radius=6)
            cx, cy = _center(self.chef)
            ui.text(surface, a, "[E]", (cx, cy - 66), size=18, color=ui.ACCENT, center=True)

    def _draw_customer_tickets(self, surface) -> None:
        a = self.game.assets
        for c in self._customers():
            cust = c.get(Customer)
            if cust.state != "waiting":
                continue
            t = c.get(Transform)
            r = self.makeable[cust.order_recipe]
            tx, ty = int(t.x), int(t.y) - 78
            ui.panel(surface, (tx - 26, ty - 4, 52, 42), ui.PANEL, border=ui.DIM)
            dish = a.image(content.asset_path(r["sprite"]))
            surface.blit(dish, dish.get_rect(center=(tx, ty + 6)))
            frac = cust.patience_left / cust.patience_max
            col = ui.GOOD if frac > 0.5 else ui.WARN if frac > 0.25 else ui.BAD
            ui.bar(surface, (tx - 22, ty + 26, 44, 5), frac, col)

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
        clock_day, clock_min = traffic.shift_clock(
            self.run.day, self.run.work_start_min,
            self.run.work_duration_min, self.elapsed,
        )
        ui.text(surface, a, f"DAY {self.run.day}  {self.location['name']}"
                + ("  [RIVAL]" if self.location.get("rival_contested") else ""),
                (16, 550), size=18)
        ui.text(surface, a, f"{traffic.weekday_label(clock_day)} "
                f"{traffic.format_clock(clock_min)}", (16, 574), size=16, color=ui.DIM)
        ui.text(surface, a, f"${self.run.cash:.2f}", (300, 550), size=22, color=ui.ACCENT)
        ui.text(surface, a, f"goal ${self.level['goal_revenue']:.0f}  day ${self.run.today['revenue']:.2f}",
                (300, 578), size=15, color=ui.DIM)
        ui.text(surface, a, f"Served {self.run.today['served']}  Lost {self.run.today['lost']}",
                (560, 550), size=16, color=ui.GOOD)
        carry = self.chef.get(Carry)
        if carry.item:
            hold, hcol = self.makeable[carry.item]["name"], ui.WHITE
        elif carry.order:
            hold, hcol = f"gathering {self.makeable[carry.order]['name']}", ui.WARN
        else:
            hold, hcol = "-", ui.DIM
        ui.text(surface, a, "Holding: " + hold, (560, 576), size=15, color=hcol)
        if self.toast_t > 0:
            ui.text(surface, a, self.toast, (config.SCREEN_W // 2, 522), size=18,
                    color=ui.ACCENT, center=True)
        ui.text(surface, a, "WASD/arrows move    E use station", (config.SCREEN_W // 2, 12),
                size=14, color=ui.DIM, center=True)
