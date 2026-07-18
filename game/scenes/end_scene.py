"""Campaign end: victory (survived the last day) or game over (went broke)."""

import pygame

import ui
from engine import config
from scenes.base import GameScene


class EndScene(GameScene):
    def __init__(self, game, run, won: bool, reason: str = ""):
        super().__init__(game, run)
        self.won = won
        self.reason = reason

    def on_input(self, input_state) -> None:
        if ui.just_pressed(self.prev_input, input_state, pygame.K_RETURN):
            self.game.running = False  # exit; the loop's pygame.quit() cleans up
        elif ui.just_pressed(self.prev_input, input_state, pygame.K_r):
            from state import RunState
            import content
            from scenes.title_scene import TitleScene

            d1 = content.day(1)
            fresh = RunState(day=1, cash=d1["starting_cash"], truck_id=d1["truck"])
            self.game.scenes.replace(TitleScene(self.game, fresh))

    def render(self, surface: pygame.Surface) -> None:
        a = self.game.assets
        cx = config.SCREEN_W // 2
        surface.fill((16, 24, 18) if self.won else (28, 16, 16))
        title = "YOU MADE IT!" if self.won else "OUT OF BUSINESS"
        ui.text(surface, a, title, (cx, 170), size=48,
                color=ui.GOOD if self.won else ui.BAD, center=True)
        if self.reason:
            ui.text(surface, a, self.reason, (cx, 230), size=20, color=ui.DIM, center=True)
        ui.text(surface, a, f"Days run: {self.run.day - 1}", (cx, 300), size=22, color=ui.WHITE, center=True)
        ui.text(surface, a, f"Final cash: ${self.run.cash:.2f}", (cx, 336), size=22, color=ui.ACCENT, center=True)
        ui.text(surface, a, f"Reputation: {self.run.reputation:.2f} / 5.00", (cx, 372), size=22,
                color=ui.WHITE, center=True)
        ui.text(surface, a, "ENTER to quit    R to play again", (cx, 470), size=20,
                color=ui.WHITE, center=True)
