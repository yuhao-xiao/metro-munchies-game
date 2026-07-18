# Game Engine Architecture

A small Pygame-based engine for 2D games. Three priorities, in order: **run fast**,
**stay simple**, and **stay legible to an AI agent editing the code**. Every design
choice below serves one of those three goals — when they conflict, simplicity wins,
because simple code is also the fastest to run and the easiest for an agent to modify
correctly.

## Design principles

1. **Flat over deep.** Prefer plain functions and shallow class hierarchies over
   inheritance chains, metaclasses, or plugin/registry magic. An agent should be able
   to `grep` a name and find one definition, not trace a chain of overrides.
2. **Composition over inheritance for entities.** Entities own plain-data components;
   behavior lives in systems that operate on components. This avoids deep `Player(Enemy(Entity))`
   trees where fixing one class breaks three others.
3. **Explicit over dynamic.** No monkey-patching, no reflection-based auto-discovery,
   no YAML/DSL config that requires cross-referencing a schema. If something needs to
   be registered, it's one visible line in a plain Python dict or list.
4. **One concern per file, small files.** An agent working on collision doesn't need to
   load rendering code into context. Files are named after what they do, not after a
   layer in an abstract framework (no `AbstractEntityFactoryProvider`).
5. **Logic is testable without a display.** Game rules (movement, collision, damage,
   scoring) never call `pygame.draw.*` or touch `pygame.display`. Rendering reads state;
   it never mutates it. This lets tests run headless and fast, and lets an agent verify
   a change without eyeballing a window.
6. **Data over code for content.** Levels, enemy stats, and dialogue live in plain
   JSON/dict data, not in Python control flow. Tuning a value is a data edit, not a
   code edit — smaller, safer diffs.
7. **Fixed-timestep update, variable-rate render.** Physics/logic step at a constant
   dt so behavior is deterministic and reproducible (important for debugging and for
   an agent reasoning about "what should happen" without floating-point surprises).

## Directory layout

```
game/
  main.py                # entry point: build Game, register scenes, run
  engine/
    core.py               # Game class: pygame init, main loop, fixed timestep
    config.py             # constants: SCREEN_W, SCREEN_H, FPS, TICK_RATE, colors
    scene.py              # Scene base class + SceneManager (stack of scenes)
    entity.py             # Entity: an id + a dict of components, nothing else
    components.py         # plain-data component classes (Transform, Velocity, Sprite, Health, ...)
    systems.py            # pure functions: movement(entities, dt), collisions(entities), ...
    input.py              # InputState: polled snapshot of keys/mouse, no event-callback spaghetti
    assets.py             # AssetStore: load-and-cache images/sounds/fonts by path
    renderer.py           # draw(surface, entities, camera) — reads state, draws, returns nothing else
    events.py             # tiny pub/sub bus for decoupled one-off signals (e.g. "player_died")
  scenes/
    menu_scene.py
    gameplay_scene.py
  content/
    entities.json          # entity archetypes: {"goblin": {"health": 10, "speed": 40, ...}}
    levels/level_01.json
  assets/
    images/  sounds/  fonts/
  tests/
    test_systems.py        # headless: construct entities, call systems, assert on components
    test_scene_flow.py
```

Rule of thumb for an agent adding a feature: **new entity type → data entry in
`content/entities.json` + maybe a new component**; **new behavior → a function in
`systems.py`**; **new screen → a file in `scenes/`**. You rarely need to touch more
than two files for one feature.

## Core loop (`engine/core.py`)

```python
class Game:
    def __init__(self):
        pygame.init()
        self.screen = pygame.display.set_mode((config.SCREEN_W, config.SCREEN_H))
        self.clock = pygame.time.Clock()
        self.assets = AssetStore()
        self.scenes = SceneManager(self)
        self.running = True

    def run(self):
        accumulator = 0.0
        while self.running:
            frame_dt = self.clock.tick(config.FPS) / 1000.0
            accumulator += frame_dt

            self.scenes.current.handle_input(InputState.poll())

            while accumulator >= config.TICK_RATE:
                self.scenes.current.update(config.TICK_RATE)
                accumulator -= config.TICK_RATE

            self.scenes.current.render(self.screen)
            pygame.display.flip()

        pygame.quit()
```

- **Fixed timestep** (`TICK_RATE`, e.g. `1/60`) makes `update()` deterministic
  regardless of framerate — no `dt` drift bugs, and behavior is reproducible run to
  run, which matters both for gameplay feel and for an agent debugging "why did the
  player clip through the wall."
- `Game` is the only object holding pygame globals (screen, clock, assets). Everything
  else receives what it needs as function arguments — no hidden singletons to hunt for.

## Entities & components (`engine/entity.py`, `components.py`)

An `Entity` is just an id plus a dict of components. No base-class behavior, no
virtual methods to override:

```python
@dataclass
class Entity:
    id: int
    components: dict[type, object] = field(default_factory=dict)

    def get(self, comp_type):
        return self.components.get(comp_type)

    def add(self, component):
        self.components[type(component)] = component
```

Components are plain dataclasses with data only, no methods:

```python
@dataclass
class Transform:
    x: float
    y: float

@dataclass
class Velocity:
    dx: float
    dy: float

@dataclass
class Sprite:
    image_path: str
```

This is intentionally a minimal ECS, not a framework — no query DSL, no component
managers. Systems just list-comprehend over `world.entities`. That's fast enough for a
"basic" game and, more importantly, an agent can read the whole entity model in under
a minute.

## Systems (`engine/systems.py`)

Systems are plain functions: `(entities, dt) -> None`, mutating components in place.
They are pure with respect to rendering — never touch `pygame.display` or `Surface`.

```python
def movement_system(entities: list[Entity], dt: float) -> None:
    for e in entities:
        t, v = e.get(Transform), e.get(Velocity)
        if t and v:
            t.x += v.dx * dt
            t.y += v.dy * dt
```

Because systems take plain data in and mutate plain data, they're trivial to unit
test without a display surface — this is where most of the test suite should live.

## Rendering (`engine/renderer.py`)

One function, called once per frame after the fixed-step updates catch up:

```python
def draw(surface: pygame.Surface, entities: list[Entity], assets: AssetStore) -> None:
    surface.fill(config.BG_COLOR)
    for e in entities:
        t, spr = e.get(Transform), e.get(Sprite)
        if t and spr:
            surface.blit(assets.image(spr.image_path), (t.x, t.y))
```

Renderer never mutates game state — keeps the update/draw boundary hard so an agent
never has to ask "does drawing this also change something?"

## Scenes (`engine/scene.py`)

```python
class Scene:
    def handle_input(self, input_state: InputState) -> None: ...
    def update(self, dt: float) -> None: ...
    def render(self, surface: pygame.Surface) -> None: ...

class SceneManager:
    def __init__(self, game): self.stack = []
    def push(self, scene): ...
    def pop(self): ...
    @property
    def current(self): return self.stack[-1]
```

A stack, not a graph — pause menu pushes on top of gameplay, popping returns to it
underneath. No transition state machine to design around for a basic engine.

## Input (`engine/input.py`)

A polled snapshot rather than a callback/event-listener system:

```python
@dataclass
class InputState:
    keys: set[int]
    mouse_pos: tuple[int, int]
    mouse_pressed: tuple[bool, bool, bool]

    @staticmethod
    def poll() -> "InputState":
        return InputState(
            keys={k for k in range(len(pygame.key.get_pressed())) if pygame.key.get_pressed()[k]},
            mouse_pos=pygame.mouse.get_pos(),
            mouse_pressed=pygame.mouse.get_pressed(),
        )
```

Game code asks "is this key currently down," which is easier to reason about (and
test, by constructing an `InputState` by hand) than subscribing to an event stream.

## Assets (`engine/assets.py`)

```python
class AssetStore:
    def __init__(self):
        self._images: dict[str, pygame.Surface] = {}

    def image(self, path: str) -> pygame.Surface:
        if path not in self._images:
            self._images[path] = pygame.image.load(path).convert_alpha()
        return self._images[path]
```

Load-once, cache-by-path. No asset manifest to keep in sync — the path in
`entities.json`/scene code *is* the reference.

## Events (`engine/events.py`)

A single-purpose pub/sub bus, used sparingly for cross-cutting one-off signals
(`"player_died"`, `"level_complete"`) where wiring a direct call would require the
emitter to know about the listener. Not used for per-frame or high-frequency
communication — that stays as direct system/component calls for speed and traceability.

```python
class EventBus:
    def __init__(self): self._subs: dict[str, list[Callable]] = {}
    def on(self, name, fn): self._subs.setdefault(name, []).append(fn)
    def emit(self, name, **data):
        for fn in self._subs.get(name, []):
            fn(**data)
```

## Content data (`content/`)

Entity archetypes and level layouts are JSON, loaded into components at spawn time.
This keeps balance/tuning changes and level edits out of Python entirely:

```json
{
  "goblin": { "health": 10, "speed": 40, "sprite": "images/goblin.png" }
}
```

## Performance notes

- `Clock.tick(FPS)` caps the frame rate; fixed-step accumulator keeps logic stable if
  a frame spikes.
- Convert all images with `.convert()`/`.convert_alpha()` on load — this is the single
  biggest Pygame blit-speed win and belongs in `AssetStore`, not scattered at call sites.
- Prefer `pygame.sprite.Group` batch operations only if profiling shows the plain-list
  scan in `systems.py` is the bottleneck — don't adopt it preemptively, since it adds
  an API surface (sprite classes, `update()` overrides) that cuts against the flat,
  data-only entity model above.
- Keep per-frame allocations low: reuse lists/dicts in hot loops rather than
  rebuilding them; measure with `cProfile` before optimizing further.

## Task recipes for agentic implementers

Concrete steps for common changes. Each recipe names the files you should need
and nothing else — if a task pulls in more files than listed, the design
principles above are being violated somewhere and it's worth asking whether
the new code belongs in an existing file instead of a new abstraction.

- **Add a new entity type (e.g. a new enemy).** Add an entry to
  `content/entities.json` with its stats and sprite path. Only touch
  `engine/components.py` if the entity needs a component that doesn't exist
  yet (e.g. `Poison`). Never hardcode a new entity's stats in Python — if
  you're tempted to, the value belongs in the JSON entry instead.
- **Add a new behavior (e.g. knockback, gravity, a new enemy AI).** Write a
  new function in `engine/systems.py` with signature `(entities, dt) -> None`,
  and call it from wherever the game's per-tick update loop lists its systems
  (typically `gameplay_scene.py`'s `update`). Keep it a pure function over
  components — no `pygame.draw.*`, no `pygame.display` calls. Add a matching
  headless test in `tests/test_systems.py` that builds entities by hand,
  calls the function, and asserts on the resulting component state.
- **Add a new component (a new kind of data an entity can carry).** Add a
  `@dataclass` to `engine/components.py` with data fields only, no methods.
  Wire it into whichever system(s) should read/write it.
- **Add a new screen (menu, pause, game-over, etc.).** Add a file in
  `scenes/` implementing `Scene` (`handle_input`, `update`, `render`). Push it
  onto `SceneManager` from wherever the transition should happen (e.g. an
  `EventBus` listener, or a key check in the scene that triggers the
  transition). Don't add scene-transition state machines — the stack in
  `SceneManager` already covers push/pop navigation.
- **Add or edit a level.** Edit or add a JSON file under `content/levels/`.
  Level-loading code (in whichever scene owns gameplay) should read this data
  to spawn entities — don't special-case level layout in Python.
- **Tune game balance (health, speed, damage, spawn rates).** Edit the
  relevant value in `content/entities.json` or the level JSON. This should
  never require a Python change.
- **Add a cross-cutting one-off signal (e.g. "boss defeated" triggers a
  cutscene and a save).** Use `engine/events.py`'s `EventBus`: `emit` from the
  system/scene that detects the condition, `on` from each listener. Don't use
  the event bus for anything that fires every frame (movement, collision) —
  that stays a direct system call for speed and traceability.
- **Add a new asset (image/sound/font).** Drop the file under
  `assets/images/`, `assets/sounds/`, or `assets/fonts/` and reference its
  path from `content/entities.json`, a level JSON, or scene code. `AssetStore`
  caches by path automatically — no manifest file to update.
- **Write or run tests.** Game-logic tests go in `tests/test_systems.py`
  (systems) or `tests/test_scene_flow.py` (scene push/pop, input handling).
  They must run headless — construct `Entity`/component objects directly,
  never open a real pygame display. Run the suite with `pytest game/` (or
  `pytest` from inside `game/`) after any change to `engine/` or `scenes/`.
- **Debug a "why did X happen" gameplay question.** Because updates run on a
  fixed timestep, the same inputs reproduce the same outcome — reproduce the
  bug with a hand-built `tests/test_systems.py` case rather than trying to
  catch it live in a running window.
- **Investigate a performance regression.** Profile with `cProfile` before
  changing anything (see Performance notes above). Don't reach for
  `pygame.sprite.Group` or other batching preemptively — the flat list scan
  in `systems.py` is the default until profiling shows it's the bottleneck.
- **Anything that feels like it needs a new abstraction layer** (a plugin
  registry, a config DSL, a base class with virtual methods, a dependency
  injection container). Don't. Re-read the Design principles section above —
  the answer is almost always "a new plain function or a new data entry."

## Why this shape is agent-friendly

- **Locality**: a task like "make enemies slower" touches `content/entities.json`
  only. "Fix a collision bug" touches `systems.py` only. An agent rarely needs to load
  more than one or two files into context to make a correct change.
- **No hidden control flow**: no decorators that register things by side effect, no
  metaclasses, no dependency injection container. Reading top-to-bottom shows what
  runs.
- **Testable in isolation**: because systems are pure functions over plain data,
  `tests/test_systems.py` can construct an `Entity` by hand, call a system, and assert
  — no display, no event loop, no mocking Pygame.
- **Small, predictable diffs**: adding a feature almost always means adding a new file
  (a scene, a system function, a data entry) rather than editing an existing deep
  hierarchy, which keeps pull requests (and agent-generated diffs) reviewable.
