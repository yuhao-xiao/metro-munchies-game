"""End-of-day summary: results, optional truck upgrade, spoilage, advance day.

Routes into EndScene when the campaign's last day is done (win) or the player is
broke (lose).
"""

import pygame

import content
import service_logic as sl
import traffic
import ui
from engine import config
from scenes.base import GameScene


class DaySummaryScene(GameScene):
    def __init__(self, game, run):
        super().__init__(game, run)
        self.level = content.day(run.day)
        self.stats = dict(run.today)  # snapshot before the next ServiceScene resets it
        self.goal = self.level["goal_revenue"]
        self.hit_goal = self.stats["revenue"] >= self.goal
        self.last_day = run.day >= content.num_days()
        self.upgrade_id = content.upgrade_for(run.truck_id)
        self.msg = ""

    def _next_button(self):
        return pygame.Rect(config.SCREEN_W // 2 - 110, 540, 220, 44)

    def _traffic_button(self):
        return pygame.Rect(config.SCREEN_W // 2 - 150, 440, 300, 38)

    def _upgrade_button(self):
        return pygame.Rect(config.SCREEN_W // 2 - 150, 486, 300, 40)

    def _upgrade_affordable(self) -> bool:
        return self.upgrade_id is not None and \
            content.trucks()[self.upgrade_id]["cost"] <= self.run.cash

    # ---- input ----
    def on_input(self, input_state) -> None:
        if ui.just_pressed(self.prev_input, input_state, pygame.K_RETURN):
            self._advance()
        if ui.just_pressed(self.prev_input, input_state, pygame.K_t):
            self._open_traffic()
        if ui.mouse_just_clicked(self.prev_input, input_state):
            pos = input_state.mouse_pos
            if self._next_button().collidepoint(pos):
                self._advance()
            elif self._traffic_button().collidepoint(pos):
                self._open_traffic()
            elif self.upgrade_id and self._upgrade_button().collidepoint(pos):
                self._buy_upgrade()

    def _open_traffic(self) -> None:
        from scenes.traffic_report_scene import TrafficReportScene

        self.game.scenes.push(TrafficReportScene(self.game, self.run, day=self.run.day))

    def _buy_upgrade(self) -> None:
        t = content.trucks()[self.upgrade_id]
        if t["cost"] > self.run.cash:
            self.msg = f"Need ${t['cost']:.0f} to upgrade"
            return
        self.run.cash -= t["cost"]
        self.run.truck_id = self.upgrade_id
        self.msg = f"Upgraded to {t['name']}!"
        self.upgrade_id = content.upgrade_for(self.run.truck_id)

    def _advance(self) -> None:
        self.run.pending_deliveries = sl.land_deliveries(
            self.run.inventory, self.run.pending_deliveries
        )
        sl.advance_spoilage(self.run.inventory, days=1)

        if self.run.cash <= 0:
            from scenes.end_scene import EndScene

            self.run.day += 1
            self.game.scenes.replace(EndScene(self.game, self.run, won=False,
                                               reason="You ran out of cash."))
            return
        if self.last_day:
            from scenes.end_scene import EndScene

            self.run.day += 1
            self.game.scenes.replace(EndScene(self.game, self.run, won=True,
                                               reason="You survived the week on the streets."))
            return

        self.run.day += 1
        from scenes.location_scene import LocationScene

        self.game.scenes.replace(LocationScene(self.game, self.run))

    # ---- render ----
    def render(self, surface: pygame.Surface) -> None:
        a = self.game.assets
        mp = pygame.mouse.get_pos()
        cx = config.SCREEN_W // 2
        surface.fill((18, 22, 20))
        ui.text(surface, a, f"DAY {self.run.day} · {traffic.weekday_name(self.run.day)} — CLOSED",
                (cx, 70), size=32, color=ui.ACCENT, center=True)
        verdict = "GOAL MET" if self.hit_goal else "MISSED GOAL"
        ui.text(surface, a, verdict, (cx, 116), size=22,
                color=ui.GOOD if self.hit_goal else ui.BAD, center=True)
        ui.text(surface, a, traffic.shift_label(
            self.run.day, self.run.work_start_min, self.run.work_duration_min),
            (cx, 145), size=14, color=ui.DIM, center=True)

        rows = [
            ("Revenue", f"${self.stats['revenue']:.2f}  (goal ${self.goal:.0f})"),
            ("Tips", f"${self.stats['tips']:.2f}"),
            ("Customers served", str(self.stats["served"])),
            ("Customers lost", str(self.stats["lost"])),
            ("Reputation", f"{self.run.reputation:.2f} / 5.00"),
            ("Cash on hand", f"${self.run.cash:.2f}"),
        ]
        y = 168
        for label, val in rows:
            ui.panel(surface, (cx - 240, y, 480, 38), ui.PANEL)
            ui.text(surface, a, label, (cx - 226, y + 9), size=19)
            img = a.font(19).render(val, True, ui.WHITE)
            surface.blit(img, img.get_rect(topright=(cx + 226, y + 9)))
            y += 44

        ui.button(surface, a, self._traffic_button(), "View foot traffic [T]", mp)

        if self.upgrade_id:
            t = content.trucks()[self.upgrade_id]
            label = f"Upgrade: {t['name']} — ${t['cost']:.0f}"
            ui.button(surface, a, self._upgrade_button(), label, mp, enabled=self._upgrade_affordable())

        nxt = "Finish the week" if self.last_day else "Next day"
        ui.button(surface, a, self._next_button(), nxt, mp)
        if self.msg:
            ui.text(surface, a, self.msg, (cx, 522), size=16, color=ui.ACCENT, center=True)
