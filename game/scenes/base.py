"""Shared base for the campaign scenes: carries RunState and tracks input edges."""

from engine.input import InputState
from engine.scene import Scene
from state import RunState


class GameScene(Scene):
    """A Scene that also holds the cross-scene RunState and the previous input
    snapshot, so subclasses can detect key/click edges via ui.just_pressed."""

    def __init__(self, game, run: RunState):
        super().__init__(game)
        self.run = run
        self.prev_input = InputState()  # empty snapshot; first frame sees fresh presses

    def handle_input(self, input_state: InputState) -> None:
        self.on_input(input_state)
        self.prev_input = input_state

    def on_input(self, input_state: InputState) -> None:
        """Override instead of handle_input so prev_input bookkeeping stays automatic."""
        ...
