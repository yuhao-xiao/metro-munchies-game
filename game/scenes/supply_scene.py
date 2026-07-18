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
while the HUD and negotiation overlay stay in screen space.

Coordinate convention matches ServiceScene: an entity with a Collider has its
Transform at the collider's TOP-LEFT; ``_center()`` converts to a centre point
for distance checks. ``_w2s()`` maps a world point to the screen via the camera.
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
    Facing,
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
    facing_system,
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
CORP_BASE_Y = 435        # storefronts sit just behind the north avenue curb
LOCAL_BASE_Y = 768       # storefronts sit just behind the south avenue curb
TRUCK_W, TRUCK_H = 240, 160
TRUCK_BASE_Y = 1070      # wheels sit on the lower service road

AVENUE_ROWS = (7, 8, 9)          # horizontal road band between the two districts
TRUCK_ROAD_ROWS = (16,)           # lower service road / food-truck loading lane
STREET_COLS = (5, 12, 18)        # vertical connector streets

# The supplied City Pack is an 8px sprite sheet.  These are deliberately kept
# as source rectangles instead of exporting a second set of one-off images: the
# supply run can borrow its whole streetscape from the pack while remaining
# easy to tune in one place.  The transparent padding around several sprites is
# useful -- it gives the tiny pixel art breathing room once it is enlarged.
CITY_PACK = "assets/CP_V1.0.4.png"
CORP_FACADES = ((32, 32, 48, 96), (112, 32, 48, 96), (192, 32, 48, 96), (272, 32, 96, 112))
LOCAL_FACADES = ((16, 176, 64, 48), (112, 176, 48, 48), (192, 176, 64, 48), (288, 176, 64, 48))
STREET_PROPS = (
    # ((432, 368, 10, 80), (2.5, 2.5)),   # street lamp
    # ((464, 368, 10, 80), (2.5, 2.5)),   # street lamp
    ((400, 160, 16, 16), (2.5, 2.5)),   # bin
    # ((432, 160, 16, 16), (2.5, 2.5)),   # bin
    ((464, 184, 16, 16), (2.5, 2.5)),   # fire hydrant
)
TREE_SPRITES = ((384, 512, 16, 32), (416, 512, 16, 32))
# Six 3×3 greenery beds.  Their upper-left tile positions leave the storefront
# façades, avenue, and lower truck lane completely clear.
GREENERY_BEDS = ((0, 1), (0, 20), (12, 1), (12, 6), (12, 15), (12, 20))
PLANTED_CELLS = {
    (top + row, left + col)
    for top, left in GREENERY_BEDS
    for row in range(3)
    for col in range(3)
}
# (x in tiles, tree base y in tiles).  The visual centre of each 64×128 tree
# lands in the middle cell of its corresponding 3×3 greenery bed.
TREE_PLACEMENTS = (
    (2.5, 2.0), (21.5, 2.0),
    (2.5, 14.0), (7.5, 14.0), (16.5, 14.0), (21.5, 14.0),
)
# Centres of sidewalk parcels between the vertical streets.  Building placement
# is constrained to these lots rather than calculated from free spacing, which
# prevents a supplier from ever landing in a traffic lane.
CORP_LOTS = (160, 544, 960, 1344)
LOCAL_LOTS = (160, 480, 672, 960, 1344)


def _center(e: Entity) -> tuple[float, float]:
    t, c = e.get(Transform), e.get(Collider)
    if c:
        return (t.x + c.w / 2, t.y + c.h / 2)
    return (t.x, t.y)


def _lot_xs(n: int, lots: tuple[int, ...]) -> list[int]:
    """Choose evenly spaced, pre-vetted sidewalk lots for ``n`` buildings."""
    if n > len(lots):
        raise ValueError("not enough sidewalk lots for supply buildings")
    if n == 0:
        return []
    if n == 1:
        return [lots[len(lots) // 2 - 1]]
    return [lots[round(i * (len(lots) - 1) / (n - 1))] for i in range(n)]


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
        self._city_crops: dict[tuple[int, int, int, int], pygame.Surface] = {}
        self._city_tiles: dict[str, pygame.Surface] = {}
        self.tilemap = self._build_tilemap()
        self.camera = tm.Camera(config.SCREEN_W, config.SCREEN_H, WORLD_W, WORLD_H)
        self._build_city()
        self.camera.center_on(*_center(self.player))

    # ---- setup ----
    def _build_tilemap(self) -> tm.TileMap:
        """Build a compact city block rather than a loose field of pavement.

        The tile keys intentionally describe street roles (lane, crosswalk,
        plaza) so the map reads like a real supply district at a glance.
        ``_tile_image`` gives those keys the City Pack's navy/steel language.
        """
        tiles: list[list[str | None]] = []
        for r in range(ROWS):
            row: list[str | None] = []
            for c in range(COLS):
                if r == 0 or c == 0 or r == ROWS - 1 or c == COLS - 1:
                    row.append("city_park")
                elif r in AVENUE_ROWS + TRUCK_ROAD_ROWS and c in STREET_COLS:
                    row.append("city_cross")
                elif r in AVENUE_ROWS + TRUCK_ROAD_ROWS:
                    row.append("city_lane_h")
                elif c in STREET_COLS:
                    row.append("city_lane_v")
                elif (r, c) in PLANTED_CELLS:
                    row.append("city_grass")
                elif r in (2, 13):
                    row.append("city_plaza")
                else:
                    row.append("city_sidewalk")
            tiles.append(row)
        return tm.TileMap(tiles, TILE)

    def _build_city(self) -> None:
        # player chef: same ECS + control setup as ServiceScene, spawned in the
        # open lane below the shops (offset from the truck so E isn't instant).
        self.player = (
            Entity()
            .add(Transform(WORLD_W / 2 - 300, TRUCK_BASE_Y - 60))
            .add(Velocity())
            .add(Facing())
            .add(Collider(40, 40))
            .add(TopDownControlled(MARKET_SPEED))
            .add(Sprite(content.asset_path("assets/images/characters/pixel people/person013.png")))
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
        self.filler_buildings: list[tuple[Entity, tuple[int, int, int, int]]] = []
        corp_lots = self._place_row(corps, CORP_SIZE, CORP_BASE_Y, CORP_LOTS)
        local_lots = self._place_row(locals_, LOCAL_SIZE, LOCAL_BASE_Y, LOCAL_LOTS)
        self._add_filler_buildings(CORP_LOTS, corp_lots, CORP_BASE_Y, CORP_SIZE, CORP_FACADES)
        self._add_filler_buildings(LOCAL_LOTS, local_lots, LOCAL_BASE_Y, LOCAL_SIZE, LOCAL_FACADES)

        # the parked truck at the bottom is a non-solid trigger: walk up + E to
        # leave for the kitchen. Only its base blocks nothing; it's a doorway.
        self.exit = (
            Entity()
            .add(Transform(WORLD_W / 2 - TRUCK_W / 2, TRUCK_BASE_Y - 56))
            .add(Collider(TRUCK_W, 56, solid=False))
        )
        self.entities.append(self.exit)

    def _place_row(self, sids: list[str], size: int, base_y: float,
                   lots: tuple[int, ...]) -> list[int]:
        """One centred row of building storefronts; the collider is only the
        building's ground base (a wide, short box), so the tall art overlaps."""
        base_h = int(size * 0.5)
        used_lots = _lot_xs(len(sids), lots)
        for cx, sid in zip(used_lots, sids):
            stall = (
                Entity()
                .add(Transform(cx - size / 2, base_y - base_h))
                .add(Collider(size, base_h))
                .add(Stall(sid))
                .add(Sprite(content.asset_path(self.suppliers[sid]["sprite"])))
            )
            self.stalls.append(stall)
            self.entities.append(stall)
        return used_lots

    def _add_filler_buildings(self, lots: tuple[int, ...], used_lots: list[int], base_y: float,
                              size: int, facades: tuple[tuple[int, int, int, int], ...]) -> None:
        """Populate unused sidewalk lots with non-interactive City Pack façades."""
        base_h = int(size * 0.5)
        for i, cx in enumerate(lots):
            if cx not in used_lots:
                building = (
                    Entity()
                    .add(Transform(cx - size / 2, base_y - base_h))
                    .add(Collider(size, base_h))
                )
                self.entities.append(building)
                self.filler_buildings.append((building, facades[i % len(facades)]))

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
            facing_system(self.entities)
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
        if key not in self._city_tiles:
            self._city_tiles[key] = self._make_city_tile(key)
        return self._city_tiles[key]

    def _make_city_tile(self, key: str) -> pygame.Surface:
        """A 64px ground tile in the supplied pack's cool urban palette.

        Buildings, lamps, signs, bins, and storefronts below are literal City
        Pack crops.  Ground is drawn here so it can tile cleanly at the game's
        larger movement grid without resampling the pack's tiny road fragments.
        """
        tile = pygame.Surface((TILE, TILE))
        asphalt, asphalt_hi, curb = (51, 60, 87), (73, 88, 119), (174, 194, 207)
        paving, paving_hi, grass = (118, 142, 154), (151, 178, 188), (67, 126, 101)
        if key in ("city_park", "city_grass"):
            tile.fill(grass)
            # Grass tufts use the same two green tones as the pack's trees.
            for x, y in ((8, 12), (42, 7), (24, 42), (54, 50), (13, 55), (36, 29)):
                pygame.draw.line(tile, (83, 153, 111), (x, y + 5), (x + 2, y), 2)
                pygame.draw.line(tile, (116, 185, 104), (x + 3, y + 5), (x + 5, y + 1), 1)
            if key == "city_grass":
                pygame.draw.rect(tile, (151, 178, 188), (0, 0, TILE, TILE), 2)
            return tile
        if key in ("city_sidewalk", "city_plaza"):
            tile.fill(paving if key == "city_sidewalk" else (135, 155, 164))
            pygame.draw.line(tile, paving_hi, (0, 3), (64, 3), 2)
            for y in range(14, 64, 18):
                pygame.draw.line(tile, (102, 123, 138), (0, y), (64, y), 1)
            for x in range(12, 64, 24):
                pygame.draw.line(tile, (102, 123, 138), (x, 14), (x, 31), 1)
                pygame.draw.line(tile, (102, 123, 138), (x + 12, 32), (x + 12, 49), 1)
            return tile

        tile.fill(asphalt)
        pygame.draw.line(tile, asphalt_hi, (0, 2), (64, 2), 2)
        pygame.draw.line(tile, (37, 43, 64), (0, 61), (64, 61), 3)
        if key == "city_lane_h":
            pygame.draw.line(tile, curb, (0, 5), (64, 5), 3)
            pygame.draw.line(tile, curb, (0, 59), (64, 59), 3)
            pygame.draw.rect(tile, (240, 224, 170), (17, 30, 30, 4))
        elif key == "city_lane_v":
            pygame.draw.line(tile, curb, (5, 0), (5, 64), 3)
            pygame.draw.line(tile, curb, (59, 0), (59, 64), 3)
            pygame.draw.rect(tile, (240, 224, 170), (30, 17, 4, 30))
        else:  # intersection
            for offset in range(8, 64, 12):
                pygame.draw.rect(tile, (224, 232, 225), (offset, 8, 6, 48))
            for offset in range(8, 64, 12):
                pygame.draw.rect(tile, (224, 232, 225), (8, offset, 48, 6))
        return tile

    def _city_crop(self, rect: tuple[int, int, int, int]) -> pygame.Surface:
        if rect not in self._city_crops:
            sheet = self.game.assets.image(content.asset_path(CITY_PACK))
            self._city_crops[rect] = sheet.subsurface(pygame.Rect(rect)).copy()
        return self._city_crops[rect]

    def _draw_district_labels(self, surface) -> None:
        pass
        # a = self.game.assets
        # for text, y in (
        #     ("DOWNTOWN WHOLESALE", CORP_BASE_Y - CORP_SIZE - 26),
        #     ("NEIGHBOURHOOD MARKET", LOCAL_BASE_Y - LOCAL_SIZE - 22),
        # ):
        #     sx, sy = self._w2s(WORLD_W / 2, y)
        #     ui.text(surface, a, text, (sx, sy), size=16, color=ui.DIM, center=True)

    def _draw_world_objects(self, surface) -> None:
        """Paint stalls, the truck and the chef back-to-front by their feet so
        the chef is occluded when walking behind a tall building."""
        drawables: list[tuple[float, callable]] = []
        # Pack props establish the lived-in street language before storefronts
        # and characters are depth-sorted over them.
        self._draw_trees(surface)
        self._draw_street_props(surface)
        for building, rect in self.filler_buildings:
            t, c = building.get(Transform), building.get(Collider)
            drawables.append((t.y + c.h, lambda surf, building=building, rect=rect:
                              self._draw_filler_building(surf, building, rect)))
        for s in self.stalls:
            t, c = s.get(Transform), s.get(Collider)
            drawables.append((t.y + c.h, lambda surf, s=s: self._draw_stall(surf, s)))
        drawables.append((TRUCK_BASE_Y, self._draw_truck))
        pt, pc = self.player.get(Transform), self.player.get(Collider)
        drawables.append((pt.y + pc.h, self._draw_player))
        for _, draw in sorted(drawables, key=lambda d: d[0]):
            draw(surface)

    @staticmethod
    def _draw_contact_shadow(surface, center: tuple[int, int], width: int, height: int,
                             alpha: int = 68) -> None:
        """A compact footprint shadow; each object supplies its own dimensions."""
        shadow = pygame.Surface((width, height), pygame.SRCALPHA)
        pygame.draw.ellipse(shadow, (19, 28, 39, alpha), shadow.get_rect())
        surface.blit(shadow, shadow.get_rect(center=center))

    def _draw_stall(self, surface, s) -> None:
        a = self.game.assets
        sup = self.suppliers[s.get(Stall).supplier_id]
        t, c = s.get(Transform), s.get(Collider)
        size = int(c.w)
        cx = t.x + c.w / 2
        base_y = t.y + c.h
        bx, by = self._w2s(cx, base_y)
        # Storefronts are broad but shallow at ground level, so their shadows
        # are footprints rather than the old square-sized generic ellipse.
        # self._draw_contact_shadow(surface, (bx + size // 12, by - 2), int(size * .72),
        #                           max(10, size // 11), 74)
        facades = CORP_FACADES if sup.get("kind") == "corp" else LOCAL_FACADES
        rect = facades[self.stalls.index(s) % len(facades)]
        source = self._city_crop(rect)
        img = pygame.transform.scale(source, (size, size))
        surface.blit(img, img.get_rect(midbottom=(bx, by)))
        is_corp = sup.get("kind") == "corp"
        badge = "CORP" if is_corp else "LOCAL"
        # Signboard treatment echoes the blue/red retail signs on the pack.
        sign = pygame.Rect(bx - size // 2, by - 17, size, 19)
        pygame.draw.rect(surface, (39, 75, 122) if is_corp else (157, 54, 69), sign)
        pygame.draw.rect(surface, (222, 235, 234), sign, 2)
        ui.text(surface, a, sup["name"], sign.center, size=14, color=ui.WHITE, center=True)
        ui.text(surface, a, f"{badge}  •  lead {sup['lead_time_days']}d  •  min {sup['min_order']}",
                (bx, by + 5), size=11, color=ui.ACCENT if is_corp else ui.DIM, center=True)

    def _draw_filler_building(self, surface, building: Entity,
                              rect: tuple[int, int, int, int]) -> None:
        """Draw a background façade with no label, collider, or interaction."""
        t, c = building.get(Transform), building.get(Collider)
        bx, by = self._w2s(t.x + c.w / 2, t.y + c.h)
        # self._draw_contact_shadow(surface, (bx + size // 12, by - 2), int(size * .72),
        #                           max(10, size // 11), 54)
        size = int(c.w)
        img = pygame.transform.scale(self._city_crop(rect), (size, size))
        surface.blit(img, img.get_rect(midbottom=(bx, by)))

    def _draw_street_props(self, surface) -> None:
        """Scatter City Pack lamps, bins, and loading crates by roads."""
        placements = ((4, 6), (11, 6), (17, 6), (22, 10), (6, 10))
        for i, (col, row) in enumerate(placements):
            rect, scale = STREET_PROPS[i % len(STREET_PROPS)]
            src = self._city_crop(rect)
            size = (int(src.get_width() * scale[0]), int(src.get_height() * scale[1]))
            img = pygame.transform.scale(src, size)
            sx, sy = self._w2s(col * TILE + TILE // 2, row * TILE + TILE // 2)
            # Tall posts barely touch the ground; bins and hydrants get a
            # slightly wider base.  Both follow the same light direction.
            footprint = 14 if src.get_height() > 32 else max(16, size[0] // 2)
            self._draw_contact_shadow(surface, (sx + 5, sy + 22), footprint, 5, 55)
            surface.blit(img, img.get_rect(midbottom=(sx, sy + 24)))
        # Orange construction barriers from the sheet visually reserve the
        # wholesale loading bay without adding an obstacle to player movement.
        # barrier = self._city_crop((400, 132, 16, 12))
        for col in (8, 9, 15, 16):
            sx, sy = self._w2s(col * TILE + 32, 6 * TILE + 40)
            self._draw_contact_shadow(surface, (sx + 5, sy + 14), 34, 7, 50)
            # surface.blit(pygame.transform.scale(barrier, (40, 30)), (sx - 20, sy - 15))

    def _draw_trees(self, surface) -> None:
        """Plant City Pack trees only at the centre of 3×3 greenery beds."""
        for i, (col, row) in enumerate(TREE_PLACEMENTS):
            if not self._tree_has_green_bed(col, row):
                continue
            src = self._city_crop(TREE_SPRITES[i % len(TREE_SPRITES)])
            tree = pygame.transform.scale(src, (64, 128))
            sx, sy = self._w2s(col * TILE, row * TILE)
            self._draw_contact_shadow(surface, (sx + 10, sy + 3), 42, 11, 76)
            surface.blit(tree, tree.get_rect(midbottom=(sx, sy)))

    def _tree_has_green_bed(self, col: float, row: float) -> bool:
        """Return whether the tree's visual centre is inside a full 3×3 green bed."""
        centre_col = int(col)
        centre_row = int(row - 1)  # tree centre is 64px above its base
        if not (1 <= centre_col < COLS - 1 and 1 <= centre_row < ROWS - 1):
            return False
        return all(
            self.tilemap.tiles[r][c] in ("city_grass", "city_park")
            for r in range(centre_row - 1, centre_row + 2)
            for c in range(centre_col - 1, centre_col + 2)
        )

    def _draw_truck(self, surface) -> None:
        a = self.game.assets
        sprite = content.trucks()[self.run.truck_id]["sprite"]
        bx, by = self._w2s(WORLD_W / 2, TRUCK_BASE_Y)
        self._draw_contact_shadow(surface, (bx + 16, by - 4), 190, 24, 82)
        img = self._scaled_image(content.asset_path(sprite), TRUCK_W, TRUCK_H)
        surface.blit(img, img.get_rect(midbottom=(bx, by)))
        ui.text(surface, a, "YOUR TRUCK — [E] to open shift", (bx, by - TRUCK_H - 16), size=14,
                color=ui.GOOD, center=True)

    def _draw_player(self, surface) -> None:
        cx, cy = _center(self.player)
        sx, sy = self._w2s(cx, cy)
        img = self._scaled_image(self.player.get(Sprite).image_path, 36, 48)
        if self.player.get(Facing).left:
            img = pygame.transform.flip(img, True, False)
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
        # A steel/navy transit placard ties the HUD to the City Pack instead of
        # the game's warmer kitchen UI.  It remains deliberately compact so the
        # street, not a menu, owns the supply-run screen.
        pygame.draw.rect(surface, (34, 43, 67), (0, 540, config.SCREEN_W, 60))
        pygame.draw.line(surface, (174, 194, 207), (0, 540), (config.SCREEN_W, 540), 3)
        pygame.draw.line(surface, (86, 105, 138), (0, 597), (config.SCREEN_W, 597), 3)
        ui.text(surface, a, f"CITY SUPPLY RUN  //  DAY {self.run.day}", (16, 550), size=17)
        ui.text(surface, a, f"CASH  ${self.run.cash:.2f}", (16, 574), size=16, color=ui.ACCENT)
        ui.text(surface, a, "WASD / arrows to walk the block     E haggle / open your truck",
                (config.SCREEN_W // 2, 12), size=14, color=(210, 221, 224), center=True)
        if self.toast_t > 0:
            ui.text(surface, a, self.toast, (config.SCREEN_W // 2, 38), size=18,
                    color=ui.ACCENT, center=True)

    # ---- deal overlay ----
    def _draw_deal(self, surface) -> None:
        a = self.game.assets
        mp = pygame.mouse.get_pos()
        overlay = pygame.Surface((config.SCREEN_W, config.SCREEN_H), pygame.SRCALPHA)
        overlay.fill((10, 8, 12, 180))
        surface.blit(overlay, (0, 0))
        ui.panel(surface, DEAL_BOX, ui.PANEL, border=ui.ACCENT)
        pygame.draw.rect(surface, (39, 75, 122), (DEAL_BOX.x + 2, DEAL_BOX.y + 2, DEAL_BOX.w - 4, 8))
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
