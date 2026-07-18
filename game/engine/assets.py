"""Load-once, cache-by-path. The path used at spawn time is the only reference."""

import pygame


class AssetStore:
    def __init__(self):
        self._images: dict = {}
        self._fonts: dict = {}

    def image(self, path: str) -> pygame.Surface:
        if path not in self._images:
            self._images[path] = pygame.image.load(path).convert_alpha()
        return self._images[path]

    def font(self, size: int) -> pygame.font.Font:
        if size not in self._fonts:
            self._fonts[size] = pygame.font.SysFont("consolas,menlo,monospace", size)
        return self._fonts[size]
