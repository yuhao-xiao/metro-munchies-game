"""Location select: a pannable/zoomable NYC map. Pick where to park; pay to move.

The map is the stylized NYC image (map_view.Camera over the world pixels); the 5
parking spots are pins on real streets. Toggling foot traffic (T) overlays the
animated pedestrian heatmap + dots so the player can read where crowds have been
before committing. Each spot pulls a different crowd and charges rent; contested
spots share customers with a rival. The choice feeds ServiceScene's spawn schedule.
"""
import pygame

import content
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
        self.locations = content.locations()
        self.anchor = {lid: tuple(self.graph.pos[self.graph.location_anchor[lid]])
                       for lid in self.locations}
        self.sel = run.location_id or next(iter(self.locations))
        self.msg = "Click a spot, then Park to start the day."
        self.map_img = mv.load_map(game.assets)
        self.cam = mv.Camera(MAP_VP, mv.world_size())
        self.cam.focus(self._loc_bbox())
        self.traffic_on = False
        self._tv = None                 # TrafficView, built lazily on first toggle
        self._view_day = run.day - 1     # yesterday — today hasn't happened yet
        self._drag = None
        self.t = 0.0                    # animation clock for the pin pulse
        self._phase = tv.pin_phases(self.locations)

    # ---- geometry ----
    def _loc_bbox(self):
        xs = [p[0] for p in self.anchor.values()]
        ys = [p[1] for p in self.anchor.values()]
        return (min(xs), min(ys), max(xs), max(ys))

    def _park_button(self):
        return pygame.Rect(560, 552, 232, 40)

    def _traffic_button(self):
        return pygame.Rect(config.SCREEN_W - 168, 20, 150, 26)

    def _zoom_btn(self, plus):
        x = MAP_VP[0] + MAP_VP[2] - 34
        return pygame.Rect(x, MAP_VP[1] + (10 if plus else 42), 26, 26)

    def _track_rect(self):
        return pygame.Rect(MAP_VP[0] + 10, MAP_VP[1] + MAP_VP[3] - 22, MAP_VP[2] - 70, 8)

    def _relocating(self):
        return self.run.location_id is not None and self.sel != self.run.location_id

    def _cost(self):
        loc = self.locations[self.sel]
        return loc["rent"] + (loc["move_cost"] if self._relocating() else 0.0)

    def _pin_screen(self, lid):
        return self.cam.world_to_screen(*self.anchor[lid])

    def _pin_hit(self, pos):
        for lid in self.locations:
            sx, sy = self._pin_screen(lid)
            if (pos[0] - sx) ** 2 + (pos[1] - sy) ** 2 <= 12 ** 2:
                return lid
        return None

    def _on_widget(self, pos):
        if self._traffic_button().collidepoint(pos):
            return "traffic"
        if self._zoom_btn(True).collidepoint(pos):
            return "zin"
        if self._zoom_btn(False).collidepoint(pos):
            return "zout"
        if self.traffic_on and self._tv and self._track_rect().inflate(14, 16).collidepoint(pos):
            return "track"
        if self._pin_hit(pos):
            return "pin"
        return None

    # ---- input ----
    def on_input(self, input_state):
        cur, prev = input_state, self.prev_input
        mvp = pygame.Rect(MAP_VP)

        if cur.wheel and mvp.collidepoint(cur.mouse_pos):
            self.cam.zoom_by(1.15 ** cur.wheel, cur.mouse_pos)
        if ui.just_pressed(prev, cur, pygame.K_t):
            self._toggle_traffic()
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
            widget = self._on_widget(cur.mouse_pos)
            if widget == "traffic":
                self._toggle_traffic()
            elif widget == "zin":
                self.cam.zoom_by(1.3)
            elif widget == "zout":
                self.cam.zoom_by(0.75)
            elif widget == "track":
                self._drag = "track"
                self._seek(cur.mouse_pos[0])
            elif self._park_button().collidepoint(cur.mouse_pos):
                self._park()
            elif mvp.collidepoint(cur.mouse_pos):
                self._drag = {"last": cur.mouse_pos, "moved": 0, "start": cur.mouse_pos}
        elif left and self._drag == "track":
            self._seek(cur.mouse_pos[0])
        elif left and isinstance(self._drag, dict):
            dx = cur.mouse_pos[0] - self._drag["last"][0]
            dy = cur.mouse_pos[1] - self._drag["last"][1]
            self.cam.pan(dx, dy)
            self._drag["moved"] += abs(dx) + abs(dy)
            self._drag["last"] = cur.mouse_pos
        elif release:
            if isinstance(self._drag, dict) and self._drag["moved"] < 6:
                hit = self._pin_hit(self._drag["start"])
                if hit:
                    self.sel = hit
            self._drag = None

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
            self.msg = "Click a spot, then Park to start the day."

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
        self.run.location_id = self.sel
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
        if self.traffic_on and self._tv is not None:
            scrim = pygame.Surface((MAP_VP[2], MAP_VP[3]), pygame.SRCALPHA)
            scrim.fill((6, 8, 16, 105))
            surface.blit(scrim, (MAP_VP[0], MAP_VP[1]))
            self._tv.draw(surface, self.cam.transform())
        for lid in self.locations:
            self._draw_pin(surface, lid)
        surface.set_clip(clip)
        pygame.draw.rect(surface, ui.DIM, MAP_VP, width=1)

        ui.text(surface, a, "NEW YORK CITY", (150, 22), size=26, color=ui.ACCENT)
        ui.text(surface, a, f"Day {self.run.day}", (14, 26), size=18)
        ui.button(surface, a, self._traffic_button(),
                  "Traffic ON [T]" if self.traffic_on else "Traffic [T]", mp, size=14)
        self._draw_zoom(surface, mp)
        if self.traffic_on and self._tv is not None:
            self._draw_scrubber(surface)

        # bottom bar first — the Park button sits on top of it and must stay clickable
        ui.panel(surface, (0, 534, config.SCREEN_W, 66), (12, 14, 18))
        ui.text(surface, a, self.msg, (14, 542), size=15, color=ui.WHITE)
        ui.text(surface, a, f"Cash ${self.run.cash:.2f}", (14, 568), size=17, color=ui.ACCENT)
        ui.text(surface, a, "drag pan · scroll zoom · T traffic", (232, 572),
                size=12, color=ui.DIM)

        self._draw_detail(surface, mp)

    def _draw_pin(self, surface, lid):
        fx, fy = self._pin_screen(lid)
        if not pygame.Rect(MAP_VP).inflate(90, 90).collidepoint(fx, fy):
            return
        loc = self.locations[lid]
        tv.draw_spot_pin(surface, self.game.assets, loc["name"], (fx, fy),
                         self.t, self._phase[lid], selected=lid == self.sel,
                         parked=lid == self.run.location_id,
                         contested=loc.get("rival_contested", False))

    def _draw_zoom(self, surface, mp):
        a = self.game.assets
        for plus in (True, False):
            r = self._zoom_btn(plus)
            ui.button(surface, a, r, "+" if plus else "-", mp, size=20)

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
        loc = self.locations[self.sel]
        box = pygame.Rect(PANEL_RECT)
        ui.panel(surface, box, ui.PANEL, border=ui.DIM)
        x = box.x + 16
        ui.text(surface, a, loc["name"], (x, box.y + 12), size=18, color=ui.ACCENT)
        ui.text(surface, a, loc["borough"], (x, box.y + 38), size=13, color=ui.DIM)

        top_crowd = sorted(loc["crowd"].items(), key=lambda kv: -kv[1])[:3]
        ui.text(surface, a, "Crowd:", (x, box.y + 66), size=14, color=ui.DIM)
        for i, (arch, _) in enumerate(top_crowd):
            nm = content.customers()[arch]["name"]
            ui.text(surface, a, f"- {nm}", (x + 8, box.y + 86 + i * 18), size=13)

        dm = traffic.effective_demand_multiplier(
            self.run.traffic_history, self.locations, self.sel, self._view_day)
        dcol = ui.GOOD if dm >= 1.1 else ui.WARN if dm >= 0.95 else ui.BAD
        label = "Demand" if self._view_day in self.run.traffic_history else "Base demand"
        ui.text(surface, a, f"{label} x{dm:.2f}", (x, box.y + 150), size=15, color=dcol)
        if loc.get("rival_contested"):
            ui.text(surface, a, "Rival contests this spot", (x, box.y + 172), size=12, color=ui.BAD)

        ui.text(surface, a, "Near suppliers:", (x, box.y + 198), size=14, color=ui.DIM)
        for i, sid in enumerate(loc["nearby_suppliers"]):
            ui.text(surface, a, f"- {content.suppliers()[sid]['name']}",
                    (x + 8, box.y + 218 + i * 17), size=12)

        forecast = traffic.weather_for_day(self.run.day, self.run.seed)
        ui.text(surface, a, f"Forecast: {forecast}", (x, box.y + 288), size=13, color=ui.DIM)
        ui.text(surface, a, f"Rent ${loc['rent']:.0f}/day", (x, box.y + 310), size=14)
        if self._relocating():
            ui.text(surface, a, f"Move here ${loc['move_cost']:.0f}", (x, box.y + 330),
                    size=14, color=ui.WARN)

        trends = {lid: traffic.location_trend(self.run.traffic_history, lid, days=7,
                                              end_day=self._view_day)
                  for lid in self.locations}
        series = [f for _, f in trends[self.sel]]
        ui.text(surface, a, "Foot traffic (7d)", (x, box.y + 366), size=13, color=ui.DIM)
        if len(series) >= 2:
            vmax = max((f for t in trends.values() for _, f in t), default=1.0) or 1.0
            ui.sparkline(surface, (x, box.y + 386, 128, 26), series, color=ui.ACCENT, vmax=vmax)
            avg = sum(series) / len(series)
            delta = (series[-1] / avg - 1) * 100 if avg else 0.0
            ui.text(surface, a, f"{delta:+.0f}%", (x + 140, box.y + 392), size=15,
                    color=ui.GOOD if delta >= 0 else ui.BAD)
        elif series:
            ui.text(surface, a, "need another day", (x, box.y + 388), size=12, color=ui.DIM)
        else:
            ui.text(surface, a, "no data yet (day 1)", (x, box.y + 388), size=12, color=ui.DIM)

        cost = self._cost()
        can = cost <= self.run.cash
        lbl = ("Park here" if not self._relocating() else "Move & park") + f"  ${cost:.0f}"
        ui.button(surface, a, self._park_button(), lbl, mp, enabled=can)
