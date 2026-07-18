"""Entry point: build the Game, seed RunState from day 1, run the day loop.

Run with:  python game/main.py            (normal Title -> Location -> Supply flow)
           python game/main.py --service  (TESTING: jump straight into the rush)
           python game/main.py --edit      (dev street-graph editor)

The default is the production flow, so this file is safe to ship to main. The
`--service` shortcut (also enabled by the env var RHK_SERVICE=1) is a testing
convenience that boots straight into the cooking scene with a stocked truck.
(sys.path[0] becomes game/, so `import engine` / `import scenes` resolve.)
"""

import os
import sys

import content
import service_logic as sl
import settings
import traffic
from engine.core import Game
from scenes.title_scene import TitleScene
from state import RunState

BGM_PATH = content.asset_path("assets/audio/The_Final_Order.mp3")

# generous prestock per ingredient so the cooking scene is playable immediately
DEV_STOCK_QTY = 30


def build_run() -> RunState:
    d1 = content.day(1)
    return RunState(day=1, cash=d1["starting_cash"], truck_id=d1["truck"])


def seed_service_defaults(run: RunState) -> None:
    """Prep a RunState so ServiceScene is playable without walking the
    Location/Supply phases first: park on a real kerb (so the district/crowd
    resolves) and fully stock the truck for its cuisine's recipes."""
    graph = traffic.load_graph()
    mid = graph.node_index.get("a_midtown", 0)
    park, _, _ = traffic.snap_to_street(graph, graph.pos[mid])
    run.park_pos = park

    truck = content.trucks()[run.truck_id]
    makeable = content.recipes_for_cuisine(truck["cuisine"])
    needed = {ing for r in makeable.values() for ing in r["ingredients"]}
    for ing in needed:
        shelf = content.ingredients()[ing]["shelf_life_days"]
        sl.add_stock(run.inventory, ing, DEV_STOCK_QTY, shelf)


def _want_service() -> bool:
    """Testing shortcut: jump straight into the cooking rush. Opt-in only, so the
    default (and anything merged to prod) stays the normal Title flow."""
    return "--service" in sys.argv or os.environ.get("RHK_SERVICE") == "1"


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
    elif _want_service():
        from scenes.service_scene import ServiceScene
        seed_service_defaults(run)
        game.scenes.push(ServiceScene(game, run))
    else:
        game.scenes.push(TitleScene(game, run))
    game.run()


if __name__ == "__main__":
    main()
