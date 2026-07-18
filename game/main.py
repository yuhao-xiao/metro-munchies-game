"""Entry point: build the Game, seed RunState from day 1, run the day loop.

Run with:  python game/main.py
(sys.path[0] becomes game/, so `import engine` / `import scenes` resolve.)
"""

import content
from engine.core import Game
from scenes.title_scene import TitleScene
from state import RunState


def build_run() -> RunState:
    d1 = content.day(1)
    return RunState(day=1, cash=d1["starting_cash"], truck_id=d1["truck"])


def main() -> None:
    game = Game()
    run = build_run()
    game.scenes.push(TitleScene(game, run))
    game.run()


if __name__ == "__main__":
    main()
