"""Game class: pygame init, main loop, fixed timestep.

Game is the only object holding pygame globals (screen, clock, assets).
Everything else receives what it needs as function arguments — no hidden
singletons to hunt for.
"""

import pygame

from engine import config
from engine.assets import AssetStore
from engine.audio import AudioManager
from engine.events import EventBus
from engine.input import InputState
from engine.scene import SceneManager


class Game:
    def __init__(self):
        pygame.init()
        self.screen = pygame.display.set_mode((config.SCREEN_W, config.SCREEN_H))
        pygame.display.set_caption("Metro Munchies")
        self.clock = pygame.time.Clock()
        self.assets = AssetStore()
        self.audio = AudioManager(self.assets)
        self.events = EventBus()
        self.scenes = SceneManager(self)
        self.running = True

    def run(self) -> None:
        accumulator = 0.0
        while self.running:
            frame_dt = self.clock.tick(config.FPS) / 1000.0
            accumulator += frame_dt

            wheel = 0
            text_input = ""
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self.running = False
                elif event.type == pygame.MOUSEWHEEL:
                    wheel += event.y
                elif event.type == pygame.TEXTINPUT:
                    text_input += event.text

            inp = InputState.poll()
            inp.wheel = wheel
            inp.text_input = text_input
            self.scenes.current.handle_input(inp)

            while accumulator >= config.TICK_RATE:
                self.scenes.current.update(config.TICK_RATE)
                accumulator -= config.TICK_RATE

            self.scenes.current.render(self.screen)
            pygame.display.flip()

        pygame.quit()
