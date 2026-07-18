"""Full-screen live map overlay: check where the crowds are mid-shift.

Pushed over ServiceScene; the kitchen, customers and shift continue underneath.
Shows the current day's pedestrian heatmap at the shift's current time, pannable,
zoomable and animated as a real-time reference for where foot traffic is.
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

VP = (0, 42, config.SCREEN_W, 502)


class MapViewScene(GameScene):
    def __init__(self, game, run, bucket=0, day=None, title="STREET TRAFFIC",
                 max_bucket=None, live_service=None):
        """`max_bucket` caps playback at "now" — mid-shift you can review the
        morning so far, but the future hasn't happened yet."""
        super().__init__(game, run)
        self.title = title
        self.live_service = live_service
        self.graph = traffic.load_graph()
        self.hoods = hoods.all_hoods()
        self.data = tv.data_from_run(run)
        self.day = day if day is not None else run.day
        if self.day not in self.data.history:
            self.day = self.data.days[-1] if self.data.days else self.day
        self.map_img = mv.load_map(game.assets)
        truck_path = content.trucks()[run.truck_id]["sprite"]
        self.truck_map_img = pygame.transform.smoothscale(
            game.assets.image(content.asset_path(truck_path)), (42, 28)
        )
        self.cam = mv.Camera(VP, mv.world_size())
        self.cam.focus(self._street_bbox())
        self.view = tv.TrafficView(self.data, self.day, seed=run.seed,
                                   max_bucket=max_bucket)
        self.view.scrubber.playing = False
        self.view.scrubber.bucket_f = float(max(0, min(traffic.NUM_BUCKETS - 1, bucket)))
        self.follow_live = live_service is not None
        self.t = 0.0
        self._drag = None
        # The key that opened this view is usually still held on the first frame.
        # Ignore close keys until they've been released once, or the overlay would
        # open and shut every frame.
        self._armed = False

    def _street_bbox(self):
        xs = [p[0] for line in self.graph.polylines for p in line]
        ys = [p[1] for line in self.graph.polylines for p in line]
        return (min(xs), min(ys), max(xs), max(ys))

    def _close_rect(self):
        return pygame.Rect(config.SCREEN_W - 108, 10, 96, 26)

    def _play_rect(self):
        return pygame.Rect(14, 556, 26, 26)

    def _track_rect(self):
        return pygame.Rect(52, 566, config.SCREEN_W - 180, 8)

    def _now_rect(self):
        return pygame.Rect(config.SCREEN_W - 100, 556, 86, 26)

    def _has_data(self):
        return self.data.day_traffic(self.day) is not None

    # ---- input ----
    def on_input(self, input_state):
        cur, prev = input_state, self.prev_input
        if not self._armed:
            if not (cur.is_down(pygame.K_m) or cur.is_down(pygame.K_ESCAPE)):
                self._armed = True
            return
        if ui.just_pressed(prev, cur, pygame.K_ESCAPE) or ui.just_pressed(prev, cur, pygame.K_m):
            self.game.scenes.pop()
            return
        if not self._has_data():
            return
        if not self.live_service and ui.just_pressed(prev, cur, pygame.K_SPACE):
            self.view.scrubber.toggle()
        if ui.just_pressed(prev, cur, pygame.K_LEFT):
            self.follow_live = False
            self.view.scrubber.nudge(-1)
        if ui.just_pressed(prev, cur, pygame.K_RIGHT):
            self.follow_live = False
            self.view.scrubber.nudge(1)
        if cur.wheel and pygame.Rect(VP).collidepoint(cur.mouse_pos):
            self.cam.zoom_by(1.15 ** cur.wheel, cur.mouse_pos)

        left = cur.mouse_pressed[0]
        press = left and not prev.mouse_pressed[0]
        if press:
            if self._close_rect().collidepoint(cur.mouse_pos):
                self.game.scenes.pop()
                return
            if self.live_service and self._now_rect().collidepoint(cur.mouse_pos):
                self.follow_live = True
                return
            if not self.live_service and self._play_rect().collidepoint(cur.mouse_pos):
                self.view.scrubber.toggle()
            elif self._track_rect().inflate(14, 16).collidepoint(cur.mouse_pos):
                self._drag = "track"
                self.follow_live = False
                self._seek(cur.mouse_pos[0])
            elif pygame.Rect(VP).collidepoint(cur.mouse_pos):
                self._drag = {"last": cur.mouse_pos}
        elif left and self._drag == "track":
            self._seek(cur.mouse_pos[0])
        elif left and isinstance(self._drag, dict):
            dx = cur.mouse_pos[0] - self._drag["last"][0]
            dy = cur.mouse_pos[1] - self._drag["last"][1]
            self.cam.pan(dx, dy)
            self._drag["last"] = cur.mouse_pos
        elif not left:
            self._drag = None

    def _seek(self, mx):
        tr = self._track_rect()
        self.follow_live = False
        self.view.scrubber.playing = False
        self.view.scrubber.seek_frac((mx - tr.x) / tr.w)

    def update(self, dt):
        self.t += dt
        if self.live_service is not None:
            self.live_service.update(dt)
            if self.game.scenes.current is not self:
                return
            clock_day, clock_min = traffic.shift_clock(
                self.run.day, self.run.work_start_min,
                self.run.work_duration_min, self.live_service.elapsed,
            )
            now_bucket = clock_min / traffic.BUCKET_MIN
            if self.follow_live:
                if clock_day != self.day:
                    self.day = clock_day
                if self._has_data():
                    self.view.follow(self.day, now_bucket, dt)
            elif self._has_data():
                # A reviewed past moment stays put while the real service clock
                # advances. Future access remains capped at the moving "now".
                self.view.scrubber.max_f = (
                    now_bucket if self.day == clock_day
                    else float(traffic.NUM_BUCKETS - 1) if self.day < clock_day
                    else 0.0
                )
                self.view.update(dt)
        elif self._has_data():
            self.view.update(dt)

    # ---- render ----
    def render(self, surface):
        a = self.game.assets
        surface.fill((10, 12, 18))
        clip = surface.get_clip()
        surface.set_clip(pygame.Rect(VP))
        mv.draw_map(surface, self.map_img, self.cam)
        scrim = pygame.Surface((VP[2], VP[3]), pygame.SRCALPHA)
        scrim.fill((6, 8, 16, 110))
        surface.blit(scrim, (VP[0], VP[1]))
        tv.draw_street_graph(surface, self.graph, self.cam.transform(),
                             color=tv.STREET_DIM)
        if self._has_data():
            self.view.draw(surface, self.cam.transform())
            day_traffic = self.data.day_traffic(self.day)
            shown_min = int(self.view.scrubber.bucket_f * traffic.BUCKET_MIN)
            tv.draw_event_markers(surface, a, day_traffic.events,
                                  self.cam.transform(), self.day, shown_min, self.t)
        for hid, h in self.hoods.items():
            cx, cy = self.cam.world_to_screen(*h["center"])
            ui.text(surface, a, h["name"], (int(cx), int(cy)), size=12,
                    color=ui.WHITE, center=True)
        if self.run.park_pos:
            tv.draw_spot_pin(surface, a, hoods.describe(self.run.park_pos),
                             self.cam.world_to_screen(*self.run.park_pos),
                             self.t, parked=True, scale=0.9, label=True,
                             truck_image=self.truck_map_img)
        surface.set_clip(clip)

        ui.panel(surface, (0, 0, config.SCREEN_W, 40), (14, 16, 22))
        if self.live_service is not None and self.follow_live:
            clock_day, clock_min = traffic.shift_clock(
                self.run.day, self.run.work_start_min,
                self.run.work_duration_min, self.live_service.elapsed,
            )
            clock = f"Day {clock_day} · {traffic.weekday_name(clock_day)} " \
                    f"{traffic.format_clock(clock_min)}"
        else:
            clock = (f"Day {self.day} · {traffic.weekday_name(self.day)} "
                     f"{traffic.format_clock(int(self.view.scrubber.bucket_f * traffic.BUCKET_MIN))}"
                     if self._has_data() else "--:--")
        ui.text(surface, a, f"{self.title}  ·  {clock}", (14, 10), size=20, color=ui.ACCENT)
        mp = pygame.mouse.get_pos()
        ui.button(surface, a, self._close_rect(), "Close [M]", mp, size=14)

        ui.panel(surface, (0, 546, config.SCREEN_W, 54), (14, 16, 22))
        if self._has_data():
            if self.live_service is None:
                pr = self._play_rect()
                ui.panel(surface, pr, ui.PANEL_HI, border=ui.DIM)
                if self.view.scrubber.playing:
                    pygame.draw.rect(surface, ui.WHITE, (pr.x + 8, pr.y + 8, 4, 11))
                    pygame.draw.rect(surface, ui.WHITE, (pr.x + 15, pr.y + 8, 4, 11))
                else:
                    pygame.draw.polygon(
                        surface, ui.WHITE,
                        [(pr.x + 9, pr.y + 7), (pr.x + 9, pr.y + 20),
                         (pr.x + 20, pr.y + 13)]
                    )
            tr = self._track_rect()
            ui.bar(surface, tr, self.view.scrubber.frac, color=ui.ACCENT, back=ui.PANEL_HI)
            sc = self.view.scrubber
            if sc.max_f is not None:   # "now" marker: the future is off-limits
                nx = int(tr.x + tr.w * (sc.max_f / (sc.n - 1)))
                pygame.draw.rect(surface, ui.WARN, (nx - 1, tr.y - 6, 3, 20))
                ui.text(surface, a, "now", (nx + 5, tr.y - 7), size=11, color=ui.WARN)
            hx = int(tr.x + tr.w * sc.frac)
            pygame.draw.rect(surface, ui.WHITE, (hx - 3, tr.y - 5, 6, 18), border_radius=2)
            ui.text(surface, a, traffic.bucket_label(sc.bucket),
                    (tr.right + 12, tr.y - 6), size=16, color=ui.ACCENT)
            if self.live_service:
                ui.button(surface, a, self._now_rect(), "Now",
                          pygame.mouse.get_pos(), size=13, enabled=not self.follow_live)
            hint = (("LIVE - shift continues · drag timeline to review"
                     if self.follow_live else
                     "PAST VIEW - shift continues · Now returns live")
                    if self.live_service else
                    "drag pan · scroll zoom · SPACE replay · < > step")
            ui.text(surface, a, hint, (14, 528), size=12,
                    color=ui.WARN if self.live_service else ui.DIM)
        else:
            ui.text(surface, a, "No traffic simulated for today yet.", (14, 566),
                    size=15, color=ui.DIM)
