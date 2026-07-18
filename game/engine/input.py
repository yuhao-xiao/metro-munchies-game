"""Polled input snapshot, not a callback/event-listener system."""

from dataclasses import dataclass, field

import pygame


@dataclass
class InputState:
    keys: set = field(default_factory=set)
    mouse_pos: tuple = (0, 0)
    mouse_pressed: tuple = (False, False, False)
    wheel: int = 0  # mouse-wheel delta for this frame (set by the loop, not poll)
    text_input: str = ""  # typed unicode text this frame, from TEXTINPUT events (set by the loop, not poll)

    @staticmethod
    def poll() -> "InputState":
        pressed = pygame.key.get_pressed()
        return InputState(
            keys={k for k in range(len(pressed)) if pressed[k]},
            mouse_pos=pygame.mouse.get_pos(),
            mouse_pressed=pygame.mouse.get_pressed(),
        )

    def is_down(self, key: int) -> bool:
        return key in self.keys
