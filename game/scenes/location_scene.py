"""Parking: drag the truck anywhere on the NYC street network and commit.

There are no preset pitches — the whole street graph is parkable. Drag the truck
marker (or click a street) and it snaps to the nearest kerb; the district you
land in sets the rent and the crowd you'll serve, while the simulated foot
traffic walking past that exact point sets your demand. Toggling foot traffic (T)
overlays yesterday's animated heatmap so the choice is informed.
"""
import pygame

import content
import hoods
import map_view as mv
import traffic
import traffic_view as tv
import ui
from engine import config
from scenes.base import GameScene

MAP_VP = (6, 58, 530, 474)          # map viewport
PANEL_RECT = (544, 58, 250, 474)    # detail panel


class LocationScene(GameScene):
    def __init__(self, game, run):
        super().__init__(game, run)
        traffic.ensure_history(run)  # simulate today's flow, record history
        self.graph = traffic.load_graph()
        self.hoods = hoods.all_hoods()
        self.map_img = mv.load_map(game.assets)
        self.cam = mv.Camera(MAP_VP, mv.world_size())
        self.cam.focus(self._street_bbox())
        # the spot being considered: start from where we're parked, else a
        # sensible default kerb near the middle of the network
        self.spot = run.park_pos or self._default_spot()
        self.msg = "Drag the truck onto any street, then Park."
        self.traffic_on = False
        self.show_hoods = True
        self._tv = None                 # TrafficView, built lazily on first toggle
        self._view_day = run.day - 1     # yesterday — today hasn't happened yet
        self._drag = None
        self.t = 0.0
        self._stats = None
        self._refresh_stats()

    # ---- geometry ----
    def _street_bbox(self):
        xs = [p[0] for line in self.graph.polylines for p in line]
        ys = [p[1] for line in self.graph.polylines for p in line]
        return (min(xs), min(ys), max(xs), max(ys))

    def _default_spot(self):
        mid = self.graph.pos[self.graph.node_index.get("a_midtown", 0)] \
            if "a_midtown" in self.graph.node_index else self.graph.pos[0]
        p, _, _ = traffic.snap_to_street(self.graph, mid)
        return p

    def _refresh_stats(self):
        self._stats = traffic.spot_stats(self.run.traffic_history, self.graph,
                                         self.spot, self._view_day)

    def _hood(self):
        return hoods.hood_of(self.spot)

    def _rent(self):
        return self._hood()["rent"]

    def _move_cost(self):
        return hoods.move_cost(self.run.park_pos, self.spot)

    def _cost(self):
        return self._rent() + self._move_cost()

    def _spot_screen(self):
        return self.cam.world_to_screen(*self.spot)

    def _park_button(self):
        return pygame.Rect(560, 552, 232, 40)

    def _traffic_button(self):
        return pygame.Rect(config.SCREEN_W - 168, 20, 150, 26)

    def _zoom_btn(self, plus):
        x = MAP_VP[0] + MAP_VP[2] - 34
        return pygame.Rect(x, MAP_VP[1] + (10 if plus else 42), 26, 26)

    def _track_rect(self):
        return pygame.Rect(MAP_VP[0] + 10, MAP_VP[1] + MAP_VP[3] - 22, MAP_VP[2] - 70, 8)

    def _on_truck(self, pos):
        sx, sy = self._spot_screen()
        return (pos[0] - sx) ** 2 + (pos[1] - sy) ** 2 <= 18 ** 2

    # ---- input ----
    def on_input(self, input_state):
        cur, prev = input_state, self.prev_input
        mvp = pygame.Rect(MAP_VP)

        if cur.wheel and mvp.collidepoint(cur.mouse_pos):
            self.cam.zoom_by(1.15 ** cur.wheel, cur.mouse_pos)
        if ui.just_pressed(prev, cur, pygame.K_t):
            self._toggle_traffic()
        if ui.just_pressed(prev, cur, pygame.K_n):
            self.show_hoods = not self.show_hoods
        if ui.just_pressed(prev, cur, pygame.K_EQUALS) or ui.just_pressed(prev, cur, pygame.K_KP_PLUS):
            self.cam.zoom_by(1.25)
        if ui.just_pressed(prev, cur, pygame.K_MINUS) or ui.just_pressed(prev, cur, pygame.K_KP_MINUS):
            self.cam.zoom_by(0.8)
        for k, dx, dy in ((pygame.K_LEFT, 24, 0), (pygame.K_RIGHT, -24, 0),
                          (pygame.K_UP, 0, 24), (pygame.K_DOWN, 0, -24)):
            if cur.is_down(k):
                self.cam.pan(dx, dy)
        if self.traffic_on and self._tv and ui.just_pressed(prev, cur, pygame.K_SPACE):
            self._tv.scrubber.toggle()

        left = cur.mouse_pressed[0]
        press = left and not prev.mouse_pressed[0]
        release = not left and prev.mouse_pressed[0]

        if press:
            if self._traffic_button().collidepoint(cur.mouse_pos):
                self._toggle_traffic()
            elif self._zoom_btn(True).collidepoint(cur.mouse_pos):
                self.cam.zoom_by(1.3)
            elif self._zoom_btn(False).collidepoint(cur.mouse_pos):
                self.cam.zoom_by(0.75)
            elif self.traffic_on and self._tv and \
                    self._track_rect().inflate(14, 16).collidepoint(cur.mouse_pos):
                self._drag = "track"
                self._seek(cur.mouse_pos[0])
            elif self._park_button().collidepoint(cur.mouse_pos):
                self._park()
            elif self._on_truck(cur.mouse_pos):
                self._drag = "truck"       # grab the truck itself
            elif mvp.collidepoint(cur.mouse_pos):
                self._drag = {"last": cur.mouse_pos, "moved": 0, "start": cur.mouse_pos}
        elif left and self._drag == "track":
            self._seek(cur.mouse_pos[0])
        elif left and self._drag == "truck":
            self._place(cur.mouse_pos)
        elif left and isinstance(self._drag, dict):
            dx = cur.mouse_pos[0] - self._drag["last"][0]
            dy = cur.mouse_pos[1] - self._drag["last"][1]
            self.cam.pan(dx, dy)
            self._drag["moved"] += abs(dx) + abs(dy)
            self._drag["last"] = cur.mouse_pos
        elif release:
            # a click on the map (not a pan) drops the truck on the nearest street
            if isinstance(self._drag, dict) and self._drag["moved"] < 6:
                self._place(self._drag["start"])
            self._drag = None

    def _place(self, screen_pos):
        """Snap a screen point onto the street network and move the truck there."""
        world = self.cam.screen_to_world(*screen_pos)
        p, _, dist = traffic.snap_to_street(self.graph, world)
        if p is None or dist > 90:
            self.msg = "No street there — drop the truck on a road."
            return
        self.spot = p
        self._refresh_stats()

    def _seek(self, mx):
        tr = self._track_rect()
        self._tv.scrubber.seek_frac((mx - tr.x) / tr.w)

    def _toggle_traffic(self):
        self.traffic_on = not self.traffic_on
        if self.traffic_on and self._tv is None:
            data = tv.data_from_run(self.run)
            if self._view_day in data.history:
                self._tv = tv.TrafficView(data, self._view_day, seed=self.run.seed)
        if self.traffic_on and self._tv is None:
            self.msg = "No traffic observed yet — check back after your first day."
        elif self.traffic_on:
            self.msg = f"Foot traffic — {traffic.weekday_label(self._view_day)}. SPACE pauses."
        else:
            self.msg = "Drag the truck onto any street, then Park."

    def update(self, dt):
        self.t += dt
        if self.traffic_on and self._tv is not None:
            self._tv.update(dt)

    def _park(self):
        cost = self._cost()
        if cost > self.run.cash:
            self.msg = f"Not enough cash for rent/move (${cost:.2f})"
            return
        self.run.cash -= cost
        self.run.park_pos = self.spot
        from scenes.supply_scene import SupplyScene
        self.game.scenes.replace(SupplyScene(self.game, self.run))

    # ---- render ----
    def render(self, surface):
        a = self.game.assets
        mp = pygame.mouse.get_pos()
        surface.fill((18, 20, 24))

        clip = surface.get_clip()
        surface.set_clip(pygame.Rect(MAP_VP))
        mv.draw_map(surface, self.map_img, self.cam)
        if self.show_hoods:
            self._draw_hoods(surface)
        if self.traffic_on and self._tv is not None:
            scrim = pygame.Surface((MAP_VP[2], MAP_VP[3]), pygame.SRCALPHA)
            scrim.fill((6, 8, 16, 105))
            surface.blit(scrim, (MAP_VP[0], MAP_VP[1]))
        # the parkable street network, always visible; it steps back to a dark
        # base when the heat overlay is on so busy streets still read
        heat_on = self.traffic_on and self._tv is not None
        tv.draw_street_graph(surface, self.graph, self.cam.transform(),
                             color=tv.STREET_DIM if heat_on else tv.STREET_COLOR)
        if heat_on:
            self._tv.draw(surface, self.cam.transform())
        self._draw_truck(surface)
        surface.set_clip(clip)
        pygame.draw.rect(surface, ui.DIM, MAP_VP, width=1)

        ui.text(surface, a, "NEW YORK CITY", (150, 22), size=26, color=ui.ACCENT)
        ui.text(surface, a, f"Day {self.run.day}", (14, 26), size=18)
        ui.button(surface, a, self._traffic_button(),
                  "Traffic ON [T]" if self.traffic_on else "Traffic [T]", mp, size=14)
        self._draw_zoom(surface, mp)
        if self.traffic_on and self._tv is not None:
            self._draw_scrubber(surface)

        ui.panel(surface, (0, 534, config.SCREEN_W, 66), (12, 14, 18))
        ui.text(surface, a, self.msg, (14, 542), size=15, color=ui.WHITE)
        ui.text(surface, a, f"Cash ${self.run.cash:.2f}", (14, 568), size=17, color=ui.ACCENT)
        ui.text(surface, a, "drag truck · drag map pan · scroll zoom · T traffic · N districts",
                (232, 572), size=12, color=ui.DIM)

        self._draw_detail(surface, mp)

    def _draw_hoods(self, surface):
        """Soft tinted discs + names, so districts read as places on the map."""
        a = self.game.assets
        s, _, _ = self.cam.transform()
        here = hoods.hood_at(self.spot)
        for hid, h in self.hoods.items():
            cx, cy = self.cam.world_to_screen(*h["center"])
            r = int(h["radius"] * s)
            if r < 4 or not pygame.Rect(MAP_VP).inflate(r * 2, r * 2).collidepoint(cx, cy):
                continue
            layer = pygame.Surface((r * 2, r * 2), pygame.SRCALPHA)
            pygame.draw.circle(layer, (*h["tint"], 46 if hid == here else 26), (r, r), r)
            pygame.draw.circle(layer, (*h["tint"], 120 if hid == here else 60), (r, r), r, 2)
            surface.blit(layer, (int(cx) - r, int(cy) - r))
            ui.text(surface, a, h["name"], (int(cx), int(cy) - 6), size=12,
                    color=ui.WHITE if hid == here else ui.DIM, center=True)

    def _draw_truck(self, surface):
        a = self.game.assets
        sx, sy = self._spot_screen()
        contested = self._stats and self._stats["contested"]
        tv.draw_spot_pin(surface, a, hoods.describe(self.spot), (sx, sy), self.t,
                         selected=True, contested=bool(contested), label=True)
        ti = a.image(content.asset_path("assets/images/ui/truck_icon.png"))
        surface.blit(pygame.transform.smoothscale(ti, (24, 24)),
                     (int(sx) - 12, int(sy) - 36))

    def _draw_zoom(self, surface, mp):
        a = self.game.assets
        for plus in (True, False):
            ui.button(surface, a, self._zoom_btn(plus), "+" if plus else "-", mp, size=20)

    def _draw_scrubber(self, surface):
        a = self.game.assets
        tr = self._track_rect()
        bg = pygame.Surface((tr.w + 60, 20), pygame.SRCALPHA)
        bg.fill((10, 12, 20, 170))
        surface.blit(bg, (tr.x - 6, tr.y - 6))
        ui.bar(surface, tr, self._tv.scrubber.frac, color=ui.ACCENT, back=ui.PANEL_HI)
        hx = int(tr.x + tr.w * self._tv.scrubber.frac)
        pygame.draw.rect(surface, ui.WHITE, (hx - 3, tr.y - 5, 6, 18), border_radius=2)
        ui.text(surface, a, traffic.bucket_label(self._tv.scrubber.bucket),
                (tr.right + 10, tr.y - 6), size=15, color=ui.ACCENT)

    def _draw_detail(self, surface, mp):
        a = self.game.assets
        hood = self._hood()
        st = self._stats or {}
        box = pygame.Rect(PANEL_RECT)
        ui.panel(surface, box, ui.PANEL, border=ui.DIM)
        x = box.x + 16
        ui.text(surface, a, hood["name"], (x, box.y + 12), size=18, color=ui.ACCENT)
        ui.text(surface, a, f"kerb at {int(self.spot[0])}, {int(self.spot[1])}",
                (x, box.y + 38), size=12, color=ui.DIM)

        # district character
        ui.text(surface, a, "Crowd here:", (x, box.y + 64), size=14, color=ui.DIM)
        top = sorted(hood["crowd"].items(), key=lambda kv: -kv[1])[:3]
        for i, (arch, _) in enumerate(top):
            nm = content.customers()[arch]["name"]
            ui.text(surface, a, f"- {nm}", (x + 8, box.y + 84 + i * 18), size=13)

        dm = st.get("demand", 1.0)
        dcol = ui.GOOD if dm >= 1.1 else ui.WARN if dm >= 0.95 else ui.BAD
        has_data = self._view_day in self.run.traffic_history
        ui.text(surface, a, f"{'Demand' if has_data else 'Base demand'} x{dm:.2f}",
                (x, box.y + 146), size=15, color=dcol)
        if st.get("contested"):
            ui.text(surface, a, "Prime kerb — rivals compete here", (x, box.y + 168),
                    size=12, color=ui.BAD)

        # how this exact kerb compares to a decent pitch
        if has_data:
            ratio = st.get("ratio", 1.0)
            ui.text(surface, a, "Passing trade", (x, box.y + 194), size=14, color=ui.DIM)
            ui.bar(surface, (x, box.y + 214, 200, 10), min(1.0, ratio / 2.0),
                   color=ui.GOOD if ratio >= 1 else ui.WARN)
            ui.text(surface, a, f"{ratio:.2f}x a decent pitch", (x, box.y + 230),
                    size=12, color=ui.DIM)

        ui.text_block(surface, a, hood["blurb"], (x, box.y + 252), size=11,
                      color=ui.DIM, max_w=box.w - 32)

        forecast = traffic.weather_for_day(self.run.day, self.run.seed)
        ui.text(surface, a, f"Forecast: {forecast}", (x, box.y + 300), size=13, color=ui.DIM)
        ui.text(surface, a, f"Rent ${hood['rent']:.0f}/day", (x, box.y + 322), size=14)
        mc = self._move_cost()
        if mc > 0:
            ui.text(surface, a, f"Drive here ${mc:.0f}", (x, box.y + 342), size=14,
                    color=ui.WARN)

        series = [f for _, f in traffic.spot_trend(self.run.traffic_history, self.graph,
                                                   self.spot, days=7,
                                                   end_day=self._view_day)]
        ui.text(surface, a, "Foot traffic here (7d)", (x, box.y + 372), size=13, color=ui.DIM)
        if len(series) >= 2:
            ui.sparkline(surface, (x, box.y + 392, 126, 26), series, color=ui.ACCENT)
            avg = sum(series) / len(series)
            delta = (series[-1] / avg - 1) * 100 if avg else 0.0
            ui.text(surface, a, f"{delta:+.0f}%", (x + 138, box.y + 398), size=15,
                    color=ui.GOOD if delta >= 0 else ui.BAD)
        elif series:
            ui.text(surface, a, "need another day", (x, box.y + 394), size=12, color=ui.DIM)
        else:
            ui.text(surface, a, "no data yet (day 1)", (x, box.y + 394), size=12, color=ui.DIM)

        cost = self._cost()
        can = cost <= self.run.cash
        label = ("Park here" if self.run.park_pos is None else "Move & park") + f"  ${cost:.0f}"
        ui.button(surface, a, self._park_button(), label, mp, enabled=can)
