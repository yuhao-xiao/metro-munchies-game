# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A small Pygame-based 2D game engine (`game/engine/`) plus a game built on it:
**Rush Hour Kitchen**, a NYC food-truck sim (`game/scenes/`, `game/main.py`).
The engine stays generic (ECS + fixed-timestep loop + scene stack); all
food-truck specifics live in `game/scenes/` and the helper modules
(`state.py`, `content.py`, `service_logic.py`, `negotiation.py`, `ui.py`) with
data in `content/*.json`. The full engine design rationale lives in
`docs/ARCHITECTURE.md`; the game concept and art pipeline in `docs/DESIGN.md`.
Read those before structural changes — they are the source of truth for *why*
the code is shaped this way.

The game is a per-day loop of three phases: **LocationScene** (clickable NYC
map — pick/relocate a parking spot), **SupplyScene** (multi-round haggling with
suppliers to stock the truck), and **ServiceScene** (the rush — walk the chef
between stations to cook, then haggle price with each customer at the window),
bookended by Title / DaySummary / End scenes.

## Setup & commands

```bash
python3 -m venv .venv && source .venv/bin/activate   # if .venv doesn't exist yet
pip install -r requirements.txt

python game/main.py    # play the game (needs a display)
pytest game/           # run the full suite (headless, no display needed)
pytest game/tests/test_service_logic.py  # a single test file
```

`game/conftest.py` adds `game/` to `sys.path` so tests do `import engine`
directly (no package install step). There is no lint/format command
configured in this repo.

## Architecture

Three priorities, in order, per `docs/ARCHITECTURE.md`: **run fast, stay
simple, stay legible to an AI agent editing the code.** When these conflict,
simplicity wins.

- **Minimal ECS, not a framework.** `Entity` (`engine/entity.py`) is just an
  id + a dict of components — no query DSL, no component managers. Components
  (`engine/components.py`) are plain dataclasses with data only, no methods.
  Systems (`engine/systems.py`) are plain functions `(entities, dt) -> None`
  that mutate components in place.
- **Systems are pure with respect to rendering.** They never touch
  `pygame.display` or a `Surface`, which is what makes them testable headless
  in `game/tests/` without a video driver. Rendering (`engine/renderer.py`) is
  a single `draw()` function that reads state and draws — it never mutates
  game state.
- **Movement/collision is split into an x-pass and a y-pass**
  (`movement_x_system`/`collision_x_system`, then
  `movement_y_system`/`collision_y_system`), each with its own AABB collision
  resolution — the standard technique to avoid corner-tunneling. Don't
  collapse these into one combined step.
- **Fixed-timestep update, variable-rate render.** `engine/core.py`'s `Game`
  loop accumulates real frame time and steps `update()` at a constant
  `config.TICK_RATE`, so gameplay logic is deterministic and reproducible
  regardless of framerate. `Game` is the only object holding pygame globals
  (screen, clock, assets); everything else receives what it needs as function
  arguments — no hidden singletons.
- **Input is a polled snapshot**, not a callback/event-listener system
  (`engine/input.py`'s `InputState.poll()` + `is_down()`), which is easier to
  construct by hand in tests than an event stream.
- **`engine/events.py`'s `EventBus`** is only for cross-cutting one-off
  signals (e.g. "player_died"), never for per-frame/high-frequency
  communication — that stays a direct system call.
- **Content is meant to be data, not code.** `docs/ARCHITECTURE.md` specifies
  that entity archetypes and levels live in JSON under `content/` and get
  loaded into components at spawn time, so balance/level edits never require
  a Python change. This directory doesn't exist yet in the current
  engine-only state — recreate it per the doc when adding a game on top of
  the engine, rather than hardcoding entity stats in Python.

`docs/ARCHITECTURE.md` also has a "Task recipes for agentic implementers"
section with concrete file-touch checklists for common changes (new entity
type, new behavior/system, new component, new screen/scene, new level, engine
balance tuning, new cross-cutting signal, new asset). Follow those recipes —
if a task pulls in more files than a recipe lists, treat that as a signal the
change is violating the engine's design principles rather than adding a new
abstraction (no plugin registries, no config DSLs, no base classes with
virtual methods, no DI containers).
