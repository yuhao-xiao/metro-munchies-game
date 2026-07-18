"""SceneManager is a stack, not a graph. No display or event loop needed to test it."""

from engine.scene import Scene, SceneManager


class FakeGame:
    """Stand-in for engine.core.Game — Scene only needs a `.game` reference."""


class RecordingScene(Scene):
    def __init__(self, game, name):
        super().__init__(game)
        self.name = name


def test_push_sets_current():
    mgr = SceneManager(FakeGame())
    a = RecordingScene(mgr.game, "a")
    mgr.push(a)
    assert mgr.current is a


def test_push_pop_returns_to_scene_underneath():
    mgr = SceneManager(FakeGame())
    gameplay = RecordingScene(mgr.game, "gameplay")
    pause = RecordingScene(mgr.game, "pause")

    mgr.push(gameplay)
    mgr.push(pause)
    assert mgr.current is pause

    mgr.pop()
    assert mgr.current is gameplay


def test_replace_swaps_top_of_stack_without_growing_it():
    mgr = SceneManager(FakeGame())
    menu = RecordingScene(mgr.game, "menu")
    gameplay = RecordingScene(mgr.game, "gameplay")

    mgr.push(menu)
    mgr.replace(gameplay)

    assert mgr.current is gameplay
    assert len(mgr.stack) == 1


def test_scene_base_methods_are_no_ops_by_default():
    scene = Scene(FakeGame())
    assert scene.handle_input(None) is None
    assert scene.update(1 / 60) is None
    assert scene.render(None) is None
