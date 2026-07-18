"""Reads state, draws, returns nothing else. Never mutates game state."""

import pygame

from engine import config
from engine.assets import AssetStore
from engine.components import Sprite, Transform


def draw(surface: pygame.Surface, entities: list, assets: AssetStore) -> None:
    surface.fill(config.BG_COLOR)
    for e in entities:
        t, spr = e.get(Transform), e.get(Sprite)
        if t and spr:
            surface.blit(assets.image(spr.image_path), (t.x, t.y))
