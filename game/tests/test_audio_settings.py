"""Audio + settings tests (headless, dummy SDL video *and* audio drivers).

Covers: AudioManager volume clamping/persistence-of-state, settings.py
load/save round-trip, and the title -> settings scene push/pop/drag flow.
"""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
import pygame
import pytest

pygame.init()
pygame.display.set_mode((1, 1))

import settings
from engine.assets import AssetStore
from engine.audio import AudioManager
from engine.input import InputState
from engine.scene import SceneManager
from scenes.settings_scene import SettingsScene
from scenes.title_scene import TitleScene
from state import RunState


@pytest.fixture(autouse=True)
def isolate_settings_file(tmp_path, monkeypatch):
    """Every test in this module gets its own settings.json — none of them
    should ever touch the real game/user_settings.json on disk."""
    monkeypatch.setattr(settings, "_PATH", tmp_path / "user_settings.json")


class FakeGame:
    def __init__(self):
        self.scenes = SceneManager(self)
        self.assets = AssetStore()
        self.audio = AudioManager(self.assets)
        self.running = True


def test_audio_manager_clamps_volumes():
    audio = AudioManager(AssetStore())
    audio.set_music_volume(1.5)
    assert audio.music_volume == 1.0
    audio.set_music_volume(-0.2)
    assert audio.music_volume == 0.0
    audio.set_sfx_volume(0.42)
    assert audio.sfx_volume == 0.42


def test_settings_round_trip():
    settings.save(settings.Settings(music_volume=0.3, sfx_volume=0.9))
    loaded = settings.load()
    assert loaded.music_volume == 0.3
    assert loaded.sfx_volume == 0.9


def test_settings_load_defaults_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "_PATH", tmp_path / "missing.json")

    loaded = settings.load()
    assert loaded.music_volume == settings.DEFAULT_MUSIC_VOLUME
    assert loaded.sfx_volume == settings.DEFAULT_SFX_VOLUME


def test_title_settings_button_pushes_settings_scene():
    game = FakeGame()
    run = RunState()
    title = TitleScene(game, run)
    game.scenes.push(title)

    pos = title._settings_rect().center
    title.handle_input(InputState(mouse_pos=pos, mouse_pressed=(True, False, False)))
    assert len(game.scenes.stack) == 2
    assert isinstance(game.scenes.current, SettingsScene)


def test_settings_esc_pops_back_to_title():
    game = FakeGame()
    run = RunState()
    title = TitleScene(game, run)
    game.scenes.push(title)
    settings_scene = SettingsScene(game)
    game.scenes.push(settings_scene)

    settings_scene.handle_input(InputState(keys={pygame.K_ESCAPE}))
    assert len(game.scenes.stack) == 1
    assert game.scenes.current is title


def test_dragging_slider_updates_audio_volume_live():
    game = FakeGame()
    scene = SettingsScene(game)
    game.scenes.push(scene)

    rect = scene._music_rect()
    prev = InputState(mouse_pos=rect.center, mouse_pressed=(True, False, False))
    scene.handle_input(prev)  # mouse-down inside the track starts a drag
    assert scene.dragging == "music"

    far_right = (rect.right, rect.centery)
    scene.handle_input(InputState(mouse_pos=far_right, mouse_pressed=(True, False, False)))
    assert game.audio.music_volume == 1.0

    scene.handle_input(InputState(mouse_pos=far_right, mouse_pressed=(False, False, False)))
    assert scene.dragging is None


def test_settings_saved_on_close():
    game = FakeGame()
    scene = SettingsScene(game)
    game.scenes.push(scene)

    game.audio.set_sfx_volume(0.77)
    scene.handle_input(InputState(keys={pygame.K_ESCAPE}))

    assert settings.load().sfx_volume == 0.77
