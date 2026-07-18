"""Full-screen live map overlay: check where the crowds are mid-shift.

Pushed over ServiceScene (which pauses underneath); M or ESC returns to the rush.
Shows the current day's pedestrian heatmap at the shift's current time, pannable,
zoomable and scrubbable — a real-time reference for where the foot traffic is.
"""
import pygame

import content
import map_view as mv
import traffic
import traffic_view as tv
import ui
from engine import config
from scenes.base import GameScene

VP = (0, 42, config.SCREEN_W, 502)


class MapViewScene(GameScene):
    def __init__(self, game, run, bucket=0, day=None, title="STREET TRAFFIC",
                 max_bucket=None):
        """`max_bucket` caps playback at "now" — mid-shift you can review the
        morning so far, but the future hasn't happened yet."""
        super().__init__(game, run)
        self.title = title
        self.graph = traffic.load_graph()
        self.locations = content.locations()
        self.anchor = {lid: tuple(self.graph.pos[self.graph.location_anchor[lid]])
                       for lid in self.locations}
        self.data = tv.data_from_run(run)
        self.day = day if day is not None else run.day
        if self.day not in self.data.history:
            self.day = self.data.days[-1] if self.data.days else self.day
        self.map_img = mv.load_map(game.assets)
        self.cam = mv.Camera(VP, mv.world_size())
        self.cam.focus(self._loc_bbox())
        self.view = tv.TrafficView(self.data, self.day, seed=run.seed,
                                   max_bucket=max_bucket)
        self.view.scrubber.playing = False
        self.view.scrubber.bucket_f = float(max(0, min(traffic.NUM_BUCKETS - 1, bucket)))
        self.t = 0.0
        self._phase = tv.pin_phases(self.locations)
        self._drag = None
        # The key that opened this view is usually still held on the first frame.
        # Ignore close keys until they've been released once, or the overlay would
        # open and shut every frame.
        self._armed = False

    def _loc_bbox(self):
        xs = [p[0] for p in self.anchor.values()]
        ys = [p[1] for p in self.anchor.values()]
        return (min(xs), min(ys), max(xs), max(ys))

    def _close_rect(self):
        return pygame.Rect(config.SCREEN_W - 108, 10, 96, 26)

    def _play_rect(self):
        return pygame.Rect(14, 556, 26, 26)

    def _track_rect(self):
        return pygame.Rect(52, 566, config.SCREEN_W - 180, 8)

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
        if ui.just_pressed(prev, cur, pygame.K_SPACE):
            self.view.scrubber.toggle()
        if ui.just_pressed(prev, cur, pygame.K_LEFT):
            self.view.scrubber.nudge(-1)
        if ui.just_pressed(prev, cur, pygame.K_RIGHT):
            self.view.scrubber.nudge(1)
        if cur.wheel and pygame.Rect(VP).collidepoint(cur.mouse_pos):
            self.cam.zoom_by(1.15 ** cur.wheel, cur.mouse_pos)

        left = cur.mouse_pressed[0]
        press = left and not prev.mouse_pressed[0]
        if press:
            if self._close_rect().collidepoint(cur.mouse_pos):
                self.game.scenes.pop()
                return
            if self._play_rect().collidepoint(cur.mouse_pos):
                self.view.scrubber.toggle()
            elif self._track_rect().inflate(14, 16).collidepoint(cur.mouse_pos):
                self._drag = "track"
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
        self.view.scrubber.seek_frac((mx - tr.x) / tr.w)

    def update(self, dt):
        self.t += dt
        if self._has_data():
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
        if self._has_data():
            self.view.draw(surface, self.cam.transform())
        for lid in self.locations:
            loc = self.locations[lid]
            parked = lid == self.run.location_id
            tv.draw_spot_pin(surface, a, loc["name"],
                             self.cam.world_to_screen(*self.anchor[lid]),
                             self.t, self._phase[lid], parked=parked,
                             contested=loc.get("rival_contested", False),
                             scale=0.9, label=parked)
        surface.set_clip(clip)

        ui.panel(surface, (0, 0, config.SCREEN_W, 40), (14, 16, 22))
        clock = traffic.bucket_label(self.view.scrubber.bucket) if self._has_data() else "--:--"
        ui.text(surface, a, f"{self.title}  ·  {clock}", (14, 10), size=20, color=ui.ACCENT)
        mp = pygame.mouse.get_pos()
        ui.button(surface, a, self._close_rect(), "Close [M]", mp, size=14)

        ui.panel(surface, (0, 546, config.SCREEN_W, 54), (14, 16, 22))
        if self._has_data():
            pr = self._play_rect()
            ui.panel(surface, pr, ui.PANEL_HI, border=ui.DIM)
            if self.view.scrubber.playing:
                pygame.draw.rect(surface, ui.WHITE, (pr.x + 8, pr.y + 8, 4, 11))
                pygame.draw.rect(surface, ui.WHITE, (pr.x + 15, pr.y + 8, 4, 11))
            else:
                pygame.draw.polygon(surface, ui.WHITE,
                                    [(pr.x + 9, pr.y + 7), (pr.x + 9, pr.y + 20), (pr.x + 20, pr.y + 13)])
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
            ui.text(surface, a, "drag pan · scroll zoom · SPACE replay morning · < > step",
                    (14, 528), size=12, color=ui.DIM)
        else:
            ui.text(surface, a, "No traffic simulated for today yet.", (14, 566),
                    size=15, color=ui.DIM)
