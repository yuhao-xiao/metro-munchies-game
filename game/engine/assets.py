"""Load-once, cache-by-path. The path used at spawn time is the only reference."""

from pathlib import Path

import pygame

_FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
_FONT_FILES = {
    "regular": "PixelifySans-Regular.ttf",
    "medium": "PixelifySans-Medium.ttf",
    "semibold": "PixelifySans-SemiBold.ttf",
    "bold": "PixelifySans-Bold.ttf",
}


class AssetStore:
    def __init__(self):
        self._images: dict = {}
        self._fonts: dict = {}
        self._sounds: dict = {}

    def image(self, path: str) -> pygame.Surface:
        if path not in self._images:
            self._images[path] = pygame.image.load(path).convert_alpha()
        return self._images[path]

    def font(self, size: int, weight: str = "regular") -> pygame.font.Font:
        key = (size, weight)
        if key not in self._fonts:
            path = _FONT_DIR / _FONT_FILES[weight]
            self._fonts[key] = pygame.font.Font(str(path), size)
        return self._fonts[key]

    def sound(self, path: str) -> pygame.mixer.Sound:
        if path not in self._sounds:
            self._sounds[path] = pygame.mixer.Sound(path)
        return self._sounds[path]
