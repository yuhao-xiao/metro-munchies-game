"""Entry point: build the Game, seed RunState from day 1, run the day loop.

Run with:  python game/main.py
           python game/main.py --edit    (dev street-graph editor)
(sys.path[0] becomes game/, so `import engine` / `import scenes` resolve.)
"""

import sys

import content
import settings
from engine.core import Game
from scenes.title_scene import TitleScene
from state import RunState

BGM_PATH = content.asset_path("assets/audio/The_Final_Order.mp3")


def build_run() -> RunState:
    d1 = content.day(1)
    return RunState(day=1, cash=d1["starting_cash"], truck_id=d1["truck"])


def main() -> None:
    game = Game()

    saved = settings.load()
    game.audio.set_music_volume(saved.music_volume)
    game.audio.set_sfx_volume(saved.sfx_volume)
    game.audio.play_music(BGM_PATH)  # loops for the whole session, across every scene

    run = build_run()
    if "--edit" in sys.argv:
        from scenes.graph_editor_scene import GraphEditorScene
        game.scenes.push(GraphEditorScene(game, run))
    else:
        game.scenes.push(TitleScene(game, run))
    game.run()


if __name__ == "__main__":
    main()
