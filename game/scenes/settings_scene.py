"""Settings screen: music + SFX volume sliders. Pushed on top of whichever
scene opened it (the title screen today); ESC or Back pops back to it
unchanged, same push/pop pattern as the traffic report overlay.

Unlike the campaign scenes, this one isn't a GameScene — it has no need for
RunState, just the Game's AudioManager — so it subclasses Scene directly.
"""

import pygame

import settings as settings_store
import ui
from engine import config
from engine.input import InputState
from engine.scene import Scene

PANEL_W = 440
PANEL_H = 260
PANEL_X = (config.SCREEN_W - PANEL_W) // 2
PANEL_Y = (config.SCREEN_H - PANEL_H) // 2
SLIDER_W = 280
SLIDER_H = 14
SLIDER_X = PANEL_X + 80
DRAG_PAD = 16  # extra vertical hit-area around the thin track, for easier grabbing


class SettingsScene(Scene):
    def __init__(self, game):
        super().__init__(game)
        self.prev_input = InputState()
        self.dragging: str | None = None  # "music" | "sfx" | None

    def _music_rect(self) -> pygame.Rect:
        return pygame.Rect(SLIDER_X, PANEL_Y + 96, SLIDER_W, SLIDER_H)

    def _sfx_rect(self) -> pygame.Rect:
        return pygame.Rect(SLIDER_X, PANEL_Y + 166, SLIDER_W, SLIDER_H)

    def _back_rect(self) -> pygame.Rect:
        return pygame.Rect(PANEL_X + PANEL_W // 2 - 90, PANEL_Y + PANEL_H - 56, 180, 40)

    def handle_input(self, input_state: InputState) -> None:
        self.on_input(input_state)
        self.prev_input = input_state

    def on_input(self, input_state: InputState) -> None:
        if ui.just_pressed(self.prev_input, input_state, pygame.K_ESCAPE):
            self._close()
            return

        pos = input_state.mouse_pos
        held = input_state.mouse_pressed[0]

        if ui.mouse_just_clicked(self.prev_input, input_state):
            if self._music_rect().inflate(0, DRAG_PAD).collidepoint(pos):
                self.dragging = "music"
            elif self._sfx_rect().inflate(0, DRAG_PAD).collidepoint(pos):
                self.dragging = "sfx"
            elif self._back_rect().collidepoint(pos):
                self._close()
                return

        if self.dragging and held:
            rect = self._music_rect() if self.dragging == "music" else self._sfx_rect()
            frac = ui.slider_frac_for_x(rect, pos[0])
            if self.dragging == "music":
                self.game.audio.set_music_volume(frac)
            else:
                self.game.audio.set_sfx_volume(frac)
        elif self.dragging and not held:
            self.dragging = None
            self._save()

    def _close(self) -> None:
        self._save()
        self.game.scenes.pop()

    def _save(self) -> None:
        audio = self.game.audio
        settings_store.save(settings_store.Settings(
            music_volume=audio.music_volume,
            sfx_volume=audio.sfx_volume,
        ))

    def render(self, surface: pygame.Surface) -> None:
        surface.fill((18, 13, 16))
        a = self.game.assets
        audio = self.game.audio
        mp = pygame.mouse.get_pos()

        ui.panel(surface, (PANEL_X, PANEL_Y, PANEL_W, PANEL_H), ui.PANEL, border=ui.ACCENT)
        ui.text(surface, a, "SETTINGS", (PANEL_X + PANEL_W // 2, PANEL_Y + 34), size=26, color=ui.ACCENT, center=True)

        ui.text(surface, a, "Music Volume", (SLIDER_X, PANEL_Y + 70), size=16, color=ui.WHITE)
        ui.slider(surface, self._music_rect(), audio.music_volume)
        ui.text(
            surface, a, f"{round(audio.music_volume * 100)}%",
            (PANEL_X + PANEL_W - 60, PANEL_Y + 92), size=14, color=ui.DIM,
        )

        ui.text(surface, a, "SFX Volume", (SLIDER_X, PANEL_Y + 140), size=16, color=ui.WHITE)
        ui.slider(surface, self._sfx_rect(), audio.sfx_volume)
        ui.text(
            surface, a, f"{round(audio.sfx_volume * 100)}%",
            (PANEL_X + PANEL_W - 60, PANEL_Y + 162), size=14, color=ui.DIM,
        )

        ui.button(surface, a, self._back_rect(), "Back", mp)
        ui.text(
            surface, a, "ESC to go back", (PANEL_X + PANEL_W // 2, PANEL_Y + PANEL_H - 10),
            size=12, color=ui.DIM, center=True,
        )
