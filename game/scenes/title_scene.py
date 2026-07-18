"""Title screen: the campaign entry point."""

import pygame

import ui
from engine import config
from scenes.base import GameScene


class TitleScene(GameScene):
    def on_input(self, input_state) -> None:
        if ui.just_pressed(self.prev_input, input_state, pygame.K_RETURN):
            from scenes.location_scene import LocationScene

            self.game.scenes.replace(LocationScene(self.game, self.run))

    def render(self, surface: pygame.Surface) -> None:
        surface.fill((26, 18, 24))
        a = self.game.assets
        cx = config.SCREEN_W // 2
        ui.text(surface, a, "RUSH HOUR KITCHEN", (cx, 200), size=44, color=ui.ACCENT, center=True)
        ui.text(surface, a, "a NYC food-truck sim", (cx, 250), size=20, color=ui.DIM, center=True)
        ui.text(surface, a, "Press ENTER to start", (cx, 360), size=24, color=ui.WHITE, center=True)
