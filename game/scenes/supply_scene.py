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

All the negotiation/buy math is unchanged from the old menu: the round-by-round
haggle state lives in a per-building ``self.deal`` dict and
``negotiation.supplier_counter`` still drives each reply. Movement/collision run
in world pixels exactly as ServiceScene's chef does (the engine systems never
knew about the screen); only the render pass offsets everything by the camera,
while the HUD and negotiation overlay stay in screen space. Decorative passersby walk sidewalk lanes (``ambient_street``) — purely
visual, no colliders.

Coordinate convention matches ServiceScene: an entity with a Collider has its
Transform at the collider's TOP-LEFT; ``_center()`` converts to a centre point
for distance checks. ``_w2s()`` maps a world point to the screen via the camera.
"""

import math

import pygame

import ambient_street
import content
import negotiation as neg
import service_logic as sl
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
OFFER_STEP = 0.05
DEAL_BOX = pygame.Rect(120, 60, 560, 500)  # negotiation overlay panel (screen space)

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
        walk_lanes = ambient_street.supply_lanes(
            tile=TILE, cols=COLS, rows=ROWS,
            avenue_rows=AVENUE_ROWS, street_cols=STREET_COLS,
            corp_front_y=CORP_BASE_Y + 58,
            local_front_y=LOCAL_BASE_Y - 58,
            truck_apron_y=TRUCK_BASE_Y - 72,
        )
        self.street_life = ambient_street.StreetLife(
            walk_lanes, seed=run.seed + run.day,
        )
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

    def _dbase(self) -> float:
        return content.ingredients()[self.deal["sel_ing"]]["base_price"]

    def _dfair(self) -> float:
        return neg.fair_unit_price(self._dsupplier(), self._dbase(), self.deal["qty"])

    def _dtotal(self) -> float:
        return self.deal["offer"] * self.deal["qty"]

    # ---- deal: transitions & actions ----
    def _open_deal(self, sid: str) -> None:
        self.deal = {
            "supplier": sid, "mode": "pick", "sel_ing": None,
            "qty": 0, "offer": 0.0, "ask": 0.0, "round": 0,
            "msg": "Pick an ingredient to haggle.",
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
        d["offer"] = round(self._dfair() * 0.90, 2)
        d["msg"] = f"{content.ingredients()[d['sel_ing']]['name']}: they ask ${d['ask']:.2f}/unit"

    def _adjust_qty(self, delta: int) -> None:
        d = self.deal
        step = max(1, self._dsupplier()["min_order"])
        d["qty"] = max(self._dsupplier()["min_order"], d["qty"] + delta * step)
        self._reset_negotiation()  # new quantity = new terms

    def _adjust_offer(self, delta: int) -> None:
        d = self.deal
        d["offer"] = max(0.05, round(d["offer"] + delta * OFFER_STEP, 2))

    def _send_offer(self) -> None:
        d = self.deal
        res = neg.supplier_counter(
            self._dsupplier(), self._dbase(), d["qty"], d["ask"], d["offer"], d["round"]
        )
        if res["decision"] == "accept":
            self._buy(res["price"])
        elif res["decision"] == "counter":
            d["ask"] = res["price"]
            d["round"] += 1
            d["msg"] = f"They counter ${d['ask']:.2f}/unit  (round {d['round'] + 1}/{neg.MAX_ROUNDS})"
        else:
            d["msg"] = "Supplier walked away. Adjust quantity and try again."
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
            "qty-":   pygame.Rect(b.x + 180, b.y + 134, 44, 40),
            "qty+":   pygame.Rect(b.x + 330, b.y + 134, 44, 40),
            "offer-": pygame.Rect(b.x + 180, b.y + 208, 44, 40),
            "offer+": pygame.Rect(b.x + 330, b.y + 208, 44, 40),
            "send":   pygame.Rect(b.x + 120, b.y + 298, 160, 44),
            "accept": pygame.Rect(b.x + 300, b.y + 298, 160, 44),
            "walk":   pygame.Rect(b.x + 120, b.y + 352, 160, 36),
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
            elif b["offer-"].collidepoint(pos):
                self._adjust_offer(-1)
            elif b["offer+"].collidepoint(pos):
                self._adjust_offer(+1)
            elif b["send"].collidepoint(pos):
                self._send_offer()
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
            return
        if ui.just_pressed(self.prev_input, input_state, pygame.K_e):
            self.want_interact = True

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
        if self.deal is None:
            self.street_life.update(dt)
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
        """Paint the block in three passes: building facades, then street life on
        top of them (tall building art only sorts by its base, so a single
        feet-y pass hid passersby under local/corp sprites), then the truck and
        chef on top of everything."""
        stalls: list[tuple[float, callable]] = []
        for s in self.stalls:
            t, c = s.get(Transform), s.get(Collider)
            stalls.append((t.y + c.h, lambda surf, s=s: self._draw_stall(surf, s)))
        for _, draw in sorted(stalls, key=lambda d: d[0]):
            draw(surface)

        actors: list[tuple[float, callable]] = []
        for feet_y, wx, wy, sprite, flip_x in self.street_life.positions():
            actors.append((
                feet_y,
                lambda surf, wx=wx, wy=wy, sprite=sprite, flip_x=flip_x:
                self._draw_passerby(surf, wx, wy, sprite, flip_x),
            ))
        for _, draw in sorted(actors, key=lambda d: d[0]):
            draw(surface)

        pt, pc = self.player.get(Transform), self.player.get(Collider)
        for _, draw in sorted(
            ((TRUCK_BASE_Y, self._draw_truck), (pt.y + pc.h, self._draw_player)),
            key=lambda d: d[0],
        ):
            draw(surface)

    def _draw_passerby(
        self, surface, wx: float, wy: float, sprite: str, flip_x: bool,
    ) -> None:
        sx, sy = self._w2s(wx, wy)
        shadow = pygame.Surface((34, 12), pygame.SRCALPHA)
        pygame.draw.ellipse(shadow, (0, 0, 0, 80), shadow.get_rect())
        surface.blit(shadow, (sx - 17, sy + 10))
        img = self.game.assets.image(sprite)
        if flip_x:
            img = pygame.transform.flip(img, True, False)
        surface.blit(img, img.get_rect(midbottom=(sx, sy + 22)))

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
        ui.text(surface, a, f"{sup['name']} — {data['name']}", (b.x + 20, b.y + 14), size=20)
        img = pygame.transform.smoothscale(a.image(content.asset_path(data["sprite"])), (56, 56))
        surface.blit(img, (b.x + 30, b.y + 60))
        ui.text(surface, a, f"base ${data['base_price']:.2f}/u", (b.x + 24, b.y + 124),
                size=13, color=ui.DIM)
        ui.text(surface, a, f"fair ${self._dfair():.2f}/u", (b.x + 24, b.y + 144),
                size=13, color=ui.DIM)
        disc = neg.bulk_discount(sup, d["qty"])
        ui.text(surface, a, f"bulk -{int(disc * 100)}%", (b.x + 24, b.y + 164),
                size=13, color=ui.GOOD if disc else ui.DIM)

        btns = self._deal_haggle_buttons()
        ui.text(surface, a, "Quantity", (b.x + 180, b.y + 112), size=14, color=ui.DIM)
        ui.button(surface, a, btns["qty-"], "-", mp)
        ui.text(surface, a, str(d["qty"]), (b.x + 277, b.y + 154), size=22, color=ui.WHITE, center=True)
        ui.button(surface, a, btns["qty+"], "+", mp)

        ui.text(surface, a, "Your offer $/unit", (b.x + 180, b.y + 186), size=14, color=ui.DIM)
        ui.button(surface, a, btns["offer-"], "-", mp)
        ui.text(surface, a, f"${d['offer']:.2f}", (b.x + 277, b.y + 228), size=22,
                color=ui.ACCENT, center=True)
        ui.button(surface, a, btns["offer+"], "+", mp)

        ui.text(surface, a, f"Their ask: ${d['ask']:.2f}/u", (b.x + 24, b.y + 262),
                size=16, color=ui.WARN)
        ui.text(surface, a, f"Total: ${self._dtotal():.2f}", (b.x + 300, b.y + 262),
                size=16, color=ui.WHITE)
        ui.button(surface, a, btns["send"], "Send offer", mp)
        ui.button(surface, a, btns["accept"], f"Accept ${d['ask']:.2f}", mp)
        ui.button(surface, a, btns["walk"], "Back", mp)
