"""Traffic Report: the end-of-day pedestrian-flow review screen.

Pushed on top of DaySummaryScene; ESC / Back pops straight back to it (the
summary keeps its snapshot underneath). Shows the NYC map with an animated heat
overlay + ambient dots, a scrubbable day timeline, per-spot trend sparklines and
a time-of-day histogram, so the player can read where the crowds have been before
choosing tomorrow's parking spot.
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

MAP_PANEL = (10, 48, 502, 360)
TREND_PANEL = (522, 48, 268, 176)
TOD_PANEL = (522, 232, 268, 176)
SCRUB_PANEL = (10, 416, 780, 40)
DETAIL_STRIP = (10, 500, 780, 92)
TREND_VISIBLE_ROWS = 6
TREND_ROW_H = 23


class TrafficReportScene(GameScene):
    def __init__(self, game, run, day=None, data=None):
        super().__init__(game, run)
        self.hoods = hoods.all_hoods()
        self.data = data if data is not None else tv.data_from_run(run)
        days = self.data.days
        want = day if day is not None else run.day
        self.day = want if want in self.data.history else (days[-1] if days else want)
        self.graph = traffic.load_graph()
        truck_path = content.trucks()[run.truck_id]["sprite"]
        self.truck_map_img = pygame.transform.smoothscale(
            game.assets.image(content.asset_path(truck_path)), (36, 24)
        )
        self.sel_hood = hoods.hood_at(run.park_pos) if run.park_pos \
            else next(iter(self.hoods))
        self.map_img = mv.load_map(game.assets)
        self.cam = mv.Camera(MAP_PANEL, mv.world_size())
        self.cam.focus(self._street_bbox())
        self.view = tv.TrafficView(self.data, self.day, seed=run.seed)
        self.t = 0.0
        self._drag = None
        self.hood_scroll = 0

    # ---- geometry ----
    def _street_bbox(self):
        xs = [p[0] for line in self.graph.polylines for p in line]
        ys = [p[1] for line in self.graph.polylines for p in line]
        return (min(xs), min(ys), max(xs), max(ys))

    def _back_rect(self):
        return pygame.Rect(688, 12, 100, 28)

    def _chip_days(self):
        return self.data.days[-7:]

    def _chip_rect(self, i):
        return pygame.Rect(214 + i * 40, 12, 34, 28)

    def _play_rect(self):
        return pygame.Rect(SCRUB_PANEL[0] + 10, SCRUB_PANEL[1] + 6, 28, 28)

    def _track_rect(self):
        return pygame.Rect(SCRUB_PANEL[0] + 52, SCRUB_PANEL[1] + 16, 610, 8)

    def _hood_center(self, hid):
        sx, sy = self.cam.world_to_screen(*self.hoods[hid]["center"])
        return (int(sx), int(sy))

    def _hood_rect(self, hid):
        cx, cy = self._hood_center(hid)
        return pygame.Rect(cx - 26, cy - 14, 52, 28)

    def _trend_order(self):
        trends = {
            hid: traffic.hood_trend(self.data.history, hid, days=7, end_day=self.day)
            for hid in self.hoods
        }
        return sorted(self.hoods, key=lambda h: -(trends[h][-1][1] if trends[h] else 0))

    def _trend_rows(self):
        px, py, pw, _ = TREND_PANEL
        order = self._trend_order()
        max_scroll = max(0, len(order) - TREND_VISIBLE_ROWS)
        self.hood_scroll = max(0, min(max_scroll, self.hood_scroll))
        visible = order[self.hood_scroll:self.hood_scroll + TREND_VISIBLE_ROWS]
        return [
            (pygame.Rect(px + 6, py + 27 + i * TREND_ROW_H, pw - 12, TREND_ROW_H - 1), hid)
            for i, hid in enumerate(visible)
        ]

    # ---- input ----
    def on_input(self, input_state):
        cur, prev = input_state, self.prev_input
        if ui.just_pressed(prev, cur, pygame.K_ESCAPE):
            self.game.scenes.pop()
            return
        if ui.just_pressed(prev, cur, pygame.K_SPACE):
            self.view.scrubber.toggle()
        if ui.just_pressed(prev, cur, pygame.K_LEFT):
            self.view.scrubber.nudge(-1)
        if ui.just_pressed(prev, cur, pygame.K_RIGHT):
            self.view.scrubber.nudge(1)
        for i, d in enumerate(self._chip_days()):
            if ui.just_pressed(prev, cur, pygame.K_1 + i):
                self._set_day(d)
        if cur.wheel:
            if pygame.Rect(TREND_PANEL).collidepoint(cur.mouse_pos):
                max_scroll = max(0, len(self.hoods) - TREND_VISIBLE_ROWS)
                self.hood_scroll = max(
                    0, min(max_scroll, self.hood_scroll - cur.wheel)
                )
            elif pygame.Rect(MAP_PANEL).collidepoint(cur.mouse_pos):
                self.cam.zoom_by(1.15 ** cur.wheel, cur.mouse_pos)

        pos = cur.mouse_pos
        left = cur.mouse_pressed[0]
        press = left and not prev.mouse_pressed[0]
        release = not left and prev.mouse_pressed[0]

        if press:
            if self._back_rect().collidepoint(pos):
                self.game.scenes.pop()
                return
            if self._play_rect().collidepoint(pos):
                self.view.scrubber.toggle()
            elif self._track_rect().inflate(12, 18).collidepoint(pos):
                self.view.scrubber.dragging = True
                self._seek(pos[0])
            elif any(self._chip_rect(i).collidepoint(pos)
                     for i in range(len(self._chip_days()))):
                for i, d in enumerate(self._chip_days()):
                    if self._chip_rect(i).collidepoint(pos):
                        self._set_day(d)
            elif any(rect.collidepoint(pos) for rect, _ in self._trend_rows()):
                for rect, hid in self._trend_rows():
                    if rect.collidepoint(pos):
                        self.sel_hood = hid
                        break
            elif pygame.Rect(MAP_PANEL).collidepoint(pos):
                self._drag = {"last": pos, "moved": 0, "start": pos}
        elif left and self.view.scrubber.dragging:
            self._seek(pos[0])
        elif left and self._drag is not None:
            dx = pos[0] - self._drag["last"][0]
            dy = pos[1] - self._drag["last"][1]
            self.cam.pan(dx, dy)
            self._drag["moved"] += abs(dx) + abs(dy)
            self._drag["last"] = pos
        elif release:
            if self._drag is not None and self._drag["moved"] < 6:
                for hid in self.hoods:
                    if self._hood_rect(hid).collidepoint(self._drag["start"]):
                        self.sel_hood = hid
            self._drag = None
            self.view.scrubber.dragging = False

    def _seek(self, mx):
        tr = self._track_rect()
        self.view.scrubber.seek_frac((mx - tr.x) / tr.w)

    def _set_day(self, d):
        self.day = d
        self.view.set_day(d)

    def update(self, dt):
        self.t += dt
        self.view.update(dt)

    # ---- render ----
    def render(self, surface):
        a = self.game.assets
        mp = pygame.mouse.get_pos()
        surface.fill((18, 22, 20))
        ui.text(surface, a, "FOOT TRAFFIC", (20, 14), size=24, color=ui.ACCENT)

        for i, d in enumerate(self._chip_days()):
            r = self._chip_rect(i)
            sel = d == self.day
            ui.panel(surface, r, ui.PANEL_HI if sel else ui.PANEL,
                     border=ui.ACCENT if sel else ui.DIM)
            ui.text(surface, a, traffic.weekday_label(d)[:2],
                    (r.centerx, r.centery - 1), size=15,
                    color=ui.WHITE if sel else ui.DIM, center=True)
        ui.button(surface, a, self._back_rect(), "Back [ESC]", mp, size=15)

        self._render_map(surface)
        self._render_trends(surface)
        self._render_time_of_day(surface)
        self._render_scrubber(surface)
        self._render_detail(surface)

    def _render_map(self, surface):
        a = self.game.assets
        prev_clip = surface.get_clip()
        surface.set_clip(pygame.Rect(MAP_PANEL))
        mv.draw_map(surface, self.map_img, self.cam)
        scrim = pygame.Surface((MAP_PANEL[2], MAP_PANEL[3]), pygame.SRCALPHA)
        scrim.fill((6, 8, 16, 95))
        surface.blit(scrim, (MAP_PANEL[0], MAP_PANEL[1]))
        tv.draw_street_graph(surface, self.graph, self.cam.transform(),
                             color=tv.STREET_DIM)
        self.view.draw(surface, self.cam.transform())
        dt = self.data.day_traffic(self.day)
        shown_min = int(self.view.scrubber.bucket_f * traffic.BUCKET_MIN)
        tv.draw_event_markers(surface, a, dt.events, self.cam.transform(),
                              self.day, shown_min, self.t)
        s, _, _ = self.cam.transform()
        for hid, h in self.hoods.items():
            cx, cy = self._hood_center(hid)
            sel = hid == self.sel_hood
            r = max(6, int(h["radius"] * s))
            layer = pygame.Surface((r * 2, r * 2), pygame.SRCALPHA)
            pygame.draw.circle(layer, (*h["tint"], 60 if sel else 26), (r, r), r)
            pygame.draw.circle(layer, (*h["tint"], 150 if sel else 70), (r, r), r, 2)
            surface.blit(layer, (cx - r, cy - r))
            ui.text(surface, a, h["name"], (cx, cy - 6), size=11,
                    color=ui.WHITE, center=True)
        if self.run.park_pos:
            tv.draw_spot_pin(surface, a, "your truck",
                             self.cam.world_to_screen(*self.run.park_pos),
                             self.t, parked=True, scale=0.8, label=True,
                             truck_image=self.truck_map_img)
        self._render_event_list(surface, dt, shown_min)
        surface.set_clip(prev_clip)
        pygame.draw.rect(surface, ui.DIM, MAP_PANEL, width=1)
        tag = f"{traffic.weekday_name(self.day)}  ·  {dt.weather}  ·  {len(dt.events)} events"
        active = traffic.events_active_at(self.data.history, self.day, shown_min)
        if active:
            tag += "  ·  ACTIVE: " + active[0]["label"]
        ui.text(surface, a, tag, (MAP_PANEL[0] + 12, MAP_PANEL[1] + MAP_PANEL[3] - 20),
                size=13, color=ui.WARN if dt.events else ui.DIM)

    def _render_event_list(self, surface, dt, shown_min):
        """Compact complete daily agenda; active rows brighten with the scrubber."""
        if not dt.events:
            return
        a = self.game.assets
        events = sorted(dt.events, key=lambda e: e.get("start_abs_min", 0))
        box = pygame.Rect(MAP_PANEL[0] + 8, MAP_PANEL[1] + 8, 230,
                          22 + len(events) * 24)
        ui.panel(surface, box, (12, 14, 20), border=ui.DIM)
        ui.text(surface, a, "CITY EVENTS", (box.x + 8, box.y + 5),
                size=11, color=ui.DIM)
        y = box.y + 22
        for event in events:
            active = traffic.event_active(event, self.day, shown_min)
            color = ui.BAD if event.get("marker") == "warn" else ui.GOOD
            pygame.draw.circle(surface, color, (box.x + 9, y + 6), 4)
            ui.text(surface, a, event.get("label", "Traffic event")[:27],
                    (box.x + 18, y), size=10, color=color if active else ui.WHITE)
            ui.text(surface, a, traffic.event_time_label(event),
                    (box.x + 18, y + 11), size=9, color=ui.WARN if active else ui.DIM)
            y += 24

    def _render_trends(self, surface):
        a = self.game.assets
        px, py, pw, ph = TREND_PANEL
        ui.panel(surface, TREND_PANEL, ui.PANEL, border=ui.DIM)
        ui.text(surface, a, "DISTRICTS · click / wheel", (px + 12, py + 8),
                size=13, color=ui.DIM)
        trends = {hid: traffic.hood_trend(self.data.history, hid, days=7,
                                          end_day=self.day)
                  for hid in self.hoods}
        vmax = max((f for t in trends.values() for _, f in t), default=1.0) or 1.0
        mp = pygame.mouse.get_pos()
        for rect, hid in self._trend_rows():
            sel = hid == self.sel_hood
            hovered = rect.collidepoint(mp)
            if sel or hovered:
                pygame.draw.rect(surface, ui.PANEL_HI, rect, border_radius=3)
            col = ui.ACCENT if sel else ui.WHITE
            y = rect.y + 4
            ui.text(surface, a, self.hoods[hid]["name"][:16], (px + 10, y),
                    size=11, color=col)
            series = [f for _, f in trends[hid]]
            if len(series) >= 2:
                ui.sparkline(surface, (px + 148, y - 2, 74, 16), series, color=col, vmax=vmax)
            else:
                ui.text(surface, a, "collecting..", (px + 148, y), size=10, color=ui.DIM)
            if series:
                img = a.font(11).render(str(int(series[-1])), True, col)
                surface.blit(img, img.get_rect(topright=(px + pw - 10, y)))
        order = self._trend_order()
        if len(order) > TREND_VISIBLE_ROWS:
            track = pygame.Rect(px + pw - 5, py + 28, 3,
                                TREND_VISIBLE_ROWS * TREND_ROW_H - 3)
            pygame.draw.rect(surface, ui.PANEL_HI, track, border_radius=2)
            thumb_h = max(18, int(track.h * TREND_VISIBLE_ROWS / len(order)))
            max_scroll = len(order) - TREND_VISIBLE_ROWS
            thumb_y = track.y + int((track.h - thumb_h) * self.hood_scroll / max_scroll)
            pygame.draw.rect(surface, ui.ACCENT,
                             (track.x, thumb_y, track.w, thumb_h), border_radius=2)

    def _render_time_of_day(self, surface):
        a = self.game.assets
        px, py, pw, ph = TOD_PANEL
        ui.panel(surface, TOD_PANEL, ui.PANEL, border=ui.DIM)
        ui.text(surface, a, "TIME OF DAY", (px + 12, py + 8), size=13, color=ui.DIM)
        ui.text(surface, a, self.hoods[self.sel_hood]["name"][:16], (px + 12, py + 26),
                size=12, color=ui.ACCENT)
        # vmax across all days for this district -> switching day stays comparable
        vmax = 1.0
        for d in self.data.days:
            dt = self.data.day_traffic(d)
            if dt and self.sel_hood in dt.hood_foot:
                vmax = max(vmax, max(dt.hood_foot[self.sel_hood]["by_bucket"]))
        dt = self.data.day_traffic(self.day)
        series = dt.hood_foot[self.sel_hood]["by_bucket"]
        chart = (px + 12, py + 48, pw - 24, ph - 92)
        ui.bar_chart(surface, chart, series, color=ui.PANEL_HI, vmax=vmax,
                     highlight=self.view.scrubber.bucket)
        # Full 24-hour axis; lunch remains a useful reference band.
        cr = pygame.Rect(chart)
        slot = cr.w / len(series)
        lx0 = int(cr.x + traffic.LUNCH_START * slot)
        lx1 = int(cr.x + traffic.LUNCH_END * slot)
        pygame.draw.line(surface, ui.GOOD, (lx0, cr.bottom + 3), (lx1, cr.bottom + 3), 2)
        ui.text(surface, a, "lunch", ((lx0 + lx1) // 2, cr.bottom + 6), size=11,
                color=ui.GOOD, center=True)
        for b, lab in ((0, "12a"), (24, "6a"), (48, "12p"), (72, "6p")):
            ui.text(surface, a, lab, (int(cr.x + b * slot), cr.bottom + 18),
                    size=11, color=ui.DIM)

    def _render_scrubber(self, surface):
        a = self.game.assets
        ui.panel(surface, SCRUB_PANEL, ui.PANEL)
        pr = self._play_rect()
        ui.panel(surface, pr, ui.PANEL_HI, border=ui.DIM)
        if self.view.scrubber.playing:  # pause icon
            pygame.draw.rect(surface, ui.WHITE, (pr.x + 9, pr.y + 8, 4, 12))
            pygame.draw.rect(surface, ui.WHITE, (pr.x + 16, pr.y + 8, 4, 12))
        else:  # play icon
            pygame.draw.polygon(surface, ui.WHITE,
                                [(pr.x + 9, pr.y + 7), (pr.x + 9, pr.y + 21), (pr.x + 21, pr.y + 14)])
        tr = self._track_rect()
        dt = self.data.day_traffic(self.day)
        day_start = (self.day - 1) * 1440
        for event in dt.events:
            start = max(0, event.get("start_abs_min", day_start) - day_start)
            end = min(1440, event.get("end_abs_min", day_start + 1440) - day_start)
            if end <= 0 or start >= 1440:
                continue
            x0 = int(tr.x + tr.w * start / 1440)
            x1 = int(tr.x + tr.w * end / 1440)
            color = ui.BAD if event.get("marker") == "warn" else ui.GOOD
            pygame.draw.rect(surface, color, (x0, tr.y - 11, max(2, x1 - x0), 4),
                             border_radius=2)
        ui.bar(surface, tr, self.view.scrubber.frac, color=ui.ACCENT, back=ui.PANEL_HI)
        hx = int(tr.x + tr.w * self.view.scrubber.frac)
        pygame.draw.rect(surface, ui.WHITE, (hx - 3, tr.y - 5, 6, 18), border_radius=2)
        ui.text(surface, a, traffic.bucket_label(self.view.scrubber.bucket),
                (tr.right + 18, tr.y - 6), size=18, color=ui.ACCENT)
        ui.text(surface, a, "SPACE play/pause · < > step · 1-7 day · drag map pan · scroll zoom",
                (tr.x, tr.y + 14), size=11, color=ui.DIM)

    def _render_detail(self, surface):
        a = self.game.assets
        px, py, pw, ph = DETAIL_STRIP
        ui.panel(surface, DETAIL_STRIP, ui.PANEL, border=ui.DIM)
        dt = self.data.day_traffic(self.day)
        foot = dt.hood_foot[self.sel_hood]
        ui.text(surface, a, self.hoods[self.sel_hood]["name"], (px + 16, py + 10),
                size=18, color=ui.ACCENT)
        # legend + hint under the name
        ui.heat_legend(surface, a, pygame.Rect(px + 16, py + 44, 150, 12))
        surface.fill(ui.WHITE, (px + 176, py + 46, 3, 3))
        ui.text(surface, a, "= pedestrians   ·   scale fixed across days",
                (px + 186, py + 44), size=11, color=ui.DIM)

        trend = [f for _, f in traffic.hood_trend(self.data.history, self.sel_hood,
                                                  days=7, end_day=self.day)]
        avg7 = sum(trend) / len(trend) if trend else foot["total"]
        vs = (foot["total"] / avg7 - 1) * 100 if avg7 else 0.0
        peak_b = foot["by_bucket"].index(max(foot["by_bucket"]))
        busiest = max(self.hoods, key=lambda h: dt.hood_foot[h]["total"])
        cells = [
            ("Day total", f"{int(foot['total'])}", ui.WHITE),
            ("7-day avg", f"{int(avg7)}", ui.WHITE),
            ("vs avg", f"{vs:+.0f}%", ui.GOOD if vs >= 0 else ui.BAD),
            ("Peak", traffic.bucket_label(peak_b), ui.WHITE),
        ]
        cx = px + 360
        for label, val, col in cells:
            ui.text(surface, a, label, (cx, py + 12), size=12, color=ui.DIM)
            ui.text(surface, a, val, (cx, py + 30), size=20, color=col)
            cx += 108
        ui.text(surface, a, f"Busiest {traffic.weekday_label(self.day)}: "
                f"{self.hoods[busiest]['name']}", (px + 16, py + 68),
                size=13, color=ui.WARN)
