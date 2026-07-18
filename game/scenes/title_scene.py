"""Title screen: the campaign entry point. The splash image fills the whole
screen as a backdrop; the menu sits on the right over a dark scrim so it stays
legible against it."""

import pygame

import content
import ui
from engine import config
from scenes.base import GameScene

RIGHT_MARGIN = 64
BUTTON_W = 260
SCRIM_W = 420
MARGIN_X = config.SCREEN_W - RIGHT_MARGIN - BUTTON_W
HEADER_CENTER_X = (MARGIN_X - 16) + (BUTTON_W + 32) // 2
LOGO_TARGET_W = 320
HAT_TARGET_W = 70


class TitleScene(GameScene):
    def __init__(self, game, run):
        super().__init__(game, run)
        raw = self.game.assets.image(content.asset_path("assets/images/splash.png"))
        scale = max(config.SCREEN_W / raw.get_width(), config.SCREEN_H / raw.get_height())
        size = (int(raw.get_width() * scale), int(raw.get_height() * scale))
        self.bg_img = pygame.transform.smoothscale(raw, size)
        self.bg_rect = self.bg_img.get_rect(center=(config.SCREEN_W // 2, config.SCREEN_H // 2))
        self.scrim = pygame.Surface((SCRIM_W, config.SCREEN_H), pygame.SRCALPHA)
        self.scrim.fill((20, 14, 18, 170))

        raw_logo = self.game.assets.image(content.asset_path("assets/logo.png"))
        logo_scale = LOGO_TARGET_W / raw_logo.get_width()
        logo_size = (LOGO_TARGET_W, int(raw_logo.get_height() * logo_scale))
        self.logo_img = pygame.transform.smoothscale(raw_logo, logo_size)
        self.logo_rect = self.logo_img.get_rect(midtop=(HEADER_CENTER_X, 108))

        raw_hat = self.game.assets.image(content.asset_path("assets/hat.png"))
        hat_scale = HAT_TARGET_W / raw_hat.get_width()
        hat_size = (HAT_TARGET_W, int(raw_hat.get_height() * hat_scale))
        self.hat_img = pygame.transform.smoothscale(raw_hat, hat_size)
        self.hat_rect = self.hat_img.get_rect(midbottom=(HEADER_CENTER_X, self.logo_rect.top + 14))

    def _start_rect(self) -> pygame.Rect:
        return pygame.Rect(MARGIN_X, 280, BUTTON_W, 48)

    def _settings_rect(self) -> pygame.Rect:
        return pygame.Rect(MARGIN_X, 340, BUTTON_W, 48)

    def _quit_rect(self) -> pygame.Rect:
        return pygame.Rect(MARGIN_X, 400, BUTTON_W, 48)

    def on_input(self, input_state) -> None:
        if ui.just_pressed(self.prev_input, input_state, pygame.K_RETURN):
            self._start()
        elif ui.just_pressed(self.prev_input, input_state, pygame.K_ESCAPE):
            self._quit()
        elif ui.mouse_just_clicked(self.prev_input, input_state):
            pos = input_state.mouse_pos
            if self._start_rect().collidepoint(pos):
                self._start()
            elif self._settings_rect().collidepoint(pos):
                self._open_settings()
            elif self._quit_rect().collidepoint(pos):
                self._quit()

    def _start(self) -> None:
        from scenes.location_scene import LocationScene

        self.game.scenes.replace(LocationScene(self.game, self.run))

    def _open_settings(self) -> None:
        from scenes.settings_scene import SettingsScene

        self.game.scenes.push(SettingsScene(self.game))

    def _quit(self) -> None:
        self.game.running = False  # exit; the loop's pygame.quit() cleans up

    def render(self, surface: pygame.Surface) -> None:
        surface.fill((26, 18, 24))
        surface.blit(self.bg_img, self.bg_rect)
        surface.blit(self.scrim, (config.SCREEN_W - SCRIM_W, 0))
        a = self.game.assets
        mp = pygame.mouse.get_pos()

        surface.blit(self.hat_img, self.hat_rect)
        surface.blit(self.logo_img, self.logo_rect)

        ui.panel(surface, (MARGIN_X - 16, 260, BUTTON_W + 32, 212), ui.PANEL)
        ui.button(surface, a, self._start_rect(), "Start Shift", mp)
        ui.button(surface, a, self._settings_rect(), "Settings", mp)
        ui.button(surface, a, self._quit_rect(), "Quit", mp)

        ui.text(surface, a, "ENTER to start   ESC to quit", (MARGIN_X, 490), size=14, color=ui.DIM)
