"""Scene base class + SceneManager: a stack, not a graph.

A pause menu pushes on top of gameplay; popping returns to it underneath.
No transition state machine to design around for a basic engine.
"""

import pygame

from engine.input import InputState


class Scene:
    def __init__(self, game: "Game"):
        self.game = game

    def handle_input(self, input_state: InputState) -> None:
        ...

    def update(self, dt: float) -> None:
        ...

    def render(self, surface: pygame.Surface) -> None:
        ...


class SceneManager:
    def __init__(self, game: "Game"):
        self.game = game
        self.stack: list[Scene] = []

    def push(self, scene: Scene) -> None:
        self.stack.append(scene)

    def pop(self) -> None:
        self.stack.pop()

    def replace(self, scene: Scene) -> None:
        if self.stack:
            self.stack.pop()
        self.stack.append(scene)

    @property
    def current(self) -> Scene:
        return self.stack[-1]
