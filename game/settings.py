"""Persisted user preferences — music/SFX volume. Deliberately separate from
RunState (state.py): RunState is per-campaign and never saved, this is a tiny
cross-session file the SettingsScene reads/writes so a volume choice survives
quitting the game.
"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path

_PATH = Path(__file__).resolve().parent / "user_settings.json"

DEFAULT_MUSIC_VOLUME = 0.6
DEFAULT_SFX_VOLUME = 0.8


@dataclass
class Settings:
    music_volume: float = DEFAULT_MUSIC_VOLUME
    sfx_volume: float = DEFAULT_SFX_VOLUME


def load() -> Settings:
    """Read the saved settings file; fall back to defaults if it's missing/bad."""
    try:
        with open(_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return Settings(
            music_volume=max(0.0, min(1.0, float(data.get("music_volume", DEFAULT_MUSIC_VOLUME)))),
            sfx_volume=max(0.0, min(1.0, float(data.get("sfx_volume", DEFAULT_SFX_VOLUME)))),
        )
    except (FileNotFoundError, json.JSONDecodeError, ValueError, TypeError, OSError):
        return Settings()


def save(settings: Settings) -> None:
    """Best-effort write; a read-only filesystem shouldn't crash the game."""
    try:
        with open(_PATH, "w", encoding="utf-8") as f:
            json.dump(asdict(settings), f)
    except OSError:
        pass
