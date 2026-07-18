"""Tiny pub/sub bus for decoupled one-off signals (e.g. "player_died").

Not for per-frame or high-frequency communication — that stays as direct
system/component calls for speed and traceability.
"""

from typing import Callable


class EventBus:
    def __init__(self):
        self._subs: dict[str, list[Callable]] = {}

    def on(self, name: str, fn: Callable) -> None:
        self._subs.setdefault(name, []).append(fn)

    def emit(self, name: str, **data) -> None:
        for fn in self._subs.get(name, []):
            fn(**data)
