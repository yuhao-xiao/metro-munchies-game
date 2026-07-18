"""Supply phase: a walkable supplier market with a scrolling camera.

Walk the chef between supplier stalls and press E to haggle at each. Selection
is spatial (mirrors ServiceScene's top-down movement + interaction overlay)
instead of a click-through menu, so stocking the truck reads as visiting real
suppliers. All the negotiation/buy math is unchanged — only the presentation and
selection differ: the round-by-round haggle state now lives in a per-stall
``self.deal`` dict, and ``negotiation.supplier_counter`` still drives each reply.

The market is now a world larger than the screen: a ``tilemap.TileMap`` of
cobblestone (ringed by grass) is the ground, and a ``tilemap.Camera`` follows the
chef and scrolls, clamping to the world edges. Movement/collision run in world
pixels exactly as before (the engine systems never knew about the screen); only
the render pass offsets everything by the camera. The HUD and the negotiation
overlay stay in screen space.

Coordinate convention matches ServiceScene: an entity with a Collider has its
Transform at the collider's TOP-LEFT; ``_center()`` converts to a centre point
for distance checks. ``_w2s()`` then maps a world point to the screen via the
camera for the actual blits.
"""

import math

import pygame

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
COLS, ROWS = 16, 12  # world = 1024 x 768, larger than the 800x600 screen
WORLD_W, WORLD_H = COLS * TILE, ROWS * TILE
WALL = 22
# walkable market floor (world coords): a 1-tile grass ring surrounds it.
MARKET_INTERIOR = pygame.Rect(TILE, TILE, (COLS - 2) * TILE, (ROWS - 2) * TILE)

MARKET_SPEED = 190.0
INTERACT_RANGE = 90.0
OFFER_STEP = 0.05
DEAL_BOX = pygame.Rect(120, 60, 560, 500)  # negotiation overlay panel (screen space)

WALL_FILL = (92, 64, 40)
WALL_EDGE = (58, 40, 26)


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
        self.wall_rects: list[pygame.Rect] = []
        self.tilemap = self._build_tilemap()
        self.camera = tm.Camera(config.SCREEN_W, config.SCREEN_H, WORLD_W, WORLD_H)
        self._build_market()
        self.camera.center_on(*_center(self.player))

    # ---- setup ----
    def _build_tilemap(self) -> tm.TileMap:
        """Cobblestone floor ringed by a one-tile grass border; a sprinkling of a
        darker cobble variant breaks up the repetition. Deterministic so the
        ground looks identical every run (no per-frame RNG in the render path)."""
        tiles: list[list[str | None]] = []
        for r in range(ROWS):
            row: list[str | None] = []
            for c in range(COLS):
                if r == 0 or c == 0 or r == ROWS - 1 or c == COLS - 1:
                    row.append("market_grass")
                elif (r * 7 + c * 3) % 5 == 0:
                    row.append("market_cobble_alt")
                else:
                    row.append("market_cobble")
            tiles.append(row)
        return tm.TileMap(tiles, TILE)

    def _build_market(self) -> None:
        self.player = (
            Entity()
            .add(Transform(MARKET_INTERIOR.centerx - 20, MARKET_INTERIOR.bottom - 150))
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
            self.wall_rects.append(r)
            self.entities.append(Entity().add(Transform(r.x, r.y)).add(Collider(r.w, r.h)))

        # one solid stall per unlocked supplier, spread across the (larger) floor
        # in a 3-wide grid so the market is worth walking — and scrolling — through.
        self.stalls: list[Entity] = []
        cols, size = 3, 64
        cell = MARKET_INTERIOR.w // cols
        for i, sid in enumerate(self.unlocked):
            cx = MARKET_INTERIOR.left + cell * (i % cols) + cell // 2
            cy = MARKET_INTERIOR.top + 130 + (i // cols) * 200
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

    # ---- camera ----
    def _w2s(self, x: float, y: float) -> tuple[int, int]:
        sx, sy = self.camera.world_to_screen(x, y)
        return (int(sx), int(sy))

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

    # ---- deal: transitions & actions (port of the old SupplyScene haggle logic) ----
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
        self.camera.center_on(*_center(self.player))
        self.toast_t = max(0.0, self.toast_t - dt)

    # ---- render ----
    def render(self, surface: pygame.Surface) -> None:
        surface.fill((24, 32, 20))
        tm.draw_tilemap(surface, self.tilemap, self.camera, self._tile_image)
        self._draw_walls(surface)
        self._draw_stalls(surface)
        self._draw_exit(surface)
        self._draw_player(surface)
        self._draw_prompt(surface)
        self._draw_hud(surface)
        if self.deal is not None:
            self._draw_deal(surface)

    def _tile_image(self, key: str):
        return self.game.assets.image(content.asset_path(f"assets/images/tiles/{key}.png"))

    def _draw_walls(self, surface) -> None:
        for w in self.wall_rects:
            sx, sy = self._w2s(w.x, w.y)
            r = pygame.Rect(sx, sy, w.w, w.h)
            pygame.draw.rect(surface, WALL_FILL, r)
            pygame.draw.rect(surface, WALL_EDGE, r, width=2)

    def _draw_stalls(self, surface) -> None:
        a = self.game.assets
        for s in self.stalls:
            sup = self.suppliers[s.get(Stall).supplier_id]
            cx, cy = _center(s)
            sx, sy = self._w2s(cx, cy)
            c = s.get(Collider)
            img = a.image(content.asset_path(sup["sprite"]))
            surface.blit(pygame.transform.smoothscale(img, (int(c.w), int(c.h))),
                         (sx - int(c.w / 2), sy - int(c.h / 2)))
            ui.text(surface, a, sup["name"], (sx, sy + c.h / 2 + 6), size=13,
                    color=ui.WHITE, center=True)
            ui.text(surface, a, f"lead {sup['lead_time_days']}d  min {sup['min_order']}",
                    (sx, sy + c.h / 2 + 22), size=11, color=ui.DIM, center=True)

    def _draw_exit(self, surface) -> None:
        a = self.game.assets
        t, c = self.exit.get(Transform), self.exit.get(Collider)
        sx, sy = self._w2s(t.x, t.y)
        rect = pygame.Rect(sx, sy, int(c.w), int(c.h))
        ui.panel(surface, rect, (40, 60, 44), border=ui.GOOD)
        ui.text(surface, a, "EXIT ▸ Kitchen", rect.center, size=13, color=ui.GOOD, center=True)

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
        pygame.draw.circle(surface, ui.ACCENT, (sx, sy), 46, width=2)
        hint = "[E] haggle" if stall is not None else "[E] leave"
        ui.text(surface, a, hint, (sx, sy - 58), size=16, color=ui.ACCENT, center=True)

    def _draw_hud(self, surface) -> None:
        a = self.game.assets
        pygame.draw.rect(surface, (18, 20, 14), (0, 540, config.SCREEN_W, 60))
        ui.text(surface, a, f"SUPPLY MARKET — Day {self.run.day}", (16, 550), size=18)
        ui.text(surface, a, f"${self.run.cash:.2f}", (16, 574), size=16, color=ui.ACCENT)
        ui.text(surface, a, "WASD/arrows move (camera follows)    E haggle / leave via EXIT",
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
        ui.text(surface, a, f"{sup['name']} — {data['name']}", (b.x + 20, b.y + 14), size=20)
        img = a.image(content.asset_path(data["sprite"]))
        surface.blit(pygame.transform.smoothscale(img, (56, 56)), (b.x + 30, b.y + 60))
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
