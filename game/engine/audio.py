"""AudioManager: a thin wrapper around pygame.mixer with two independent volume
knobs (music, SFX). Music streams through pygame.mixer.music (one track looping
forever); SFX play as one-shot Sound objects cached by AssetStore.

Mirrors the rest of the engine: no game-specific paths or content baked in here
— callers (main.py, scenes) pass in whichever track/clip they want played.
Mixer init can fail on machines with no audio device (CI, some Linux boxes);
that's caught once here so the rest of the engine never has to think about it.
"""

import pygame

from engine.assets import AssetStore

DEFAULT_MUSIC_VOLUME = 0.6
DEFAULT_SFX_VOLUME = 0.8


class AudioManager:
    def __init__(self, assets: AssetStore):
        self.assets = assets
        self.music_volume = DEFAULT_MUSIC_VOLUME
        self.sfx_volume = DEFAULT_SFX_VOLUME
        self._music_path: str | None = None
        try:
            pygame.mixer.init()
            self.available = True
        except pygame.error:
            self.available = False  # no audio device — volumes still track for UI/tests

    def play_music(self, path: str, loop: bool = True) -> None:
        """Start looping `path` unless it's already the track playing."""
        if self._music_path == path and self.available and pygame.mixer.music.get_busy():
            return
        self._music_path = path
        if not self.available:
            return
        pygame.mixer.music.load(path)
        pygame.mixer.music.set_volume(self.music_volume)
        pygame.mixer.music.play(-1 if loop else 0)

    def set_music_volume(self, vol: float) -> None:
        self.music_volume = max(0.0, min(1.0, vol))
        if self.available:
            pygame.mixer.music.set_volume(self.music_volume)

    def set_sfx_volume(self, vol: float) -> None:
        self.sfx_volume = max(0.0, min(1.0, vol))

    def play_sfx(self, path: str) -> None:
        if not self.available or self.sfx_volume <= 0:
            return
        sound = self.assets.sound(path)
        sound.set_volume(self.sfx_volume)
        sound.play()
