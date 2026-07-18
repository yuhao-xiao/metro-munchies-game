"""Load-and-cache the game's JSON content, and resolve asset paths.

Content is data (ARCHITECTURE principle #6): trucks, recipes, ingredients,
customers, suppliers, locations and per-day levels all live as JSON under the
repo-root `content/` dir and are read here — never hardcoded in Python.

Sprite paths inside the JSON are written relative to `game/` (e.g.
"assets/images/food/burger.png"). `asset_path()` resolves them to absolute so
the game runs from any working directory and the engine's AssetStore can cache
them unchanged.
"""

import json
from pathlib import Path

_GAME_DIR = Path(__file__).resolve().parent  # .../game
_CONTENT_DIR = _GAME_DIR.parent / "content"  # .../content

_cache: dict[str, dict] = {}


def asset_path(rel: str) -> str:
    """Resolve a game-relative asset path (as stored in JSON) to an absolute path."""
    return str(_GAME_DIR / rel)


def _load(name: str) -> dict:
    if name not in _cache:
        with open(_CONTENT_DIR / f"{name}.json", encoding="utf-8") as f:
            _cache[name] = json.load(f)
    return _cache[name]


def trucks() -> dict:
    return _load("trucks")


def recipes() -> dict:
    return _load("recipes")


def ingredients() -> dict:
    return _load("ingredients")


def customers() -> dict:
    return _load("customers")


def suppliers() -> dict:
    return _load("suppliers")


def traffic_map() -> dict:
    """The NYC street graph the traffic simulation walks."""
    return _load("traffic_map")


def traffic_profiles() -> dict:
    """Data-calibrated hourly and weekly pedestrian activity curves."""
    return _load("traffic_profiles")


def traffic_events() -> dict:
    """Templates used to build deterministic, time-bounded city events."""
    return _load("traffic_events")


def neighborhoods() -> dict:
    """Districts the truck can park in: rent, crowd character, blurb."""
    return _load("neighborhoods")


def service_layout() -> dict | None:
    """Hand-drawn wall/counter collider layout for ServiceScene, saved by the
    in-truck collider editor (press L while playing). None if nothing has been
    saved yet — ServiceScene falls back to its built-in geometry in that case."""
    if "service_layout" in _cache:
        return _cache["service_layout"]
    path = _CONTENT_DIR / "service_layout.json"
    if not path.exists():
        return None
    with open(path, encoding="utf-8") as f:
        _cache["service_layout"] = json.load(f)
    return _cache["service_layout"]


def day(n: int) -> dict:
    key = f"levels/day_{n:02d}"
    if key not in _cache:
        with open(_CONTENT_DIR / "levels" / f"day_{n:02d}.json", encoding="utf-8") as f:
            _cache[key] = json.load(f)
    return _cache[key]


def num_days() -> int:
    """How many day_NN.json levels make up the campaign."""
    return len(list((_CONTENT_DIR / "levels").glob("day_*.json")))


def upgrade_for(truck_id: str) -> str | None:
    """The truck (if any) whose unlocks_from is this truck — i.e. its next tier."""
    for tid, t in trucks().items():
        if t.get("unlocks_from") == truck_id:
            return tid
    return None


def recipes_for_cuisine(cuisine: str) -> dict:
    """Recipes a given truck's cuisine can make (plus universal 'sides')."""
    return {
        rid: r
        for rid, r in recipes().items()
        if r["cuisine"] == cuisine or r["cuisine"] == "sides"
    }
