"""Plain-data components. No methods, no behavior — systems.py owns all logic."""

from dataclasses import dataclass, field


@dataclass
class Transform:
    x: float
    y: float


@dataclass
class Velocity:
    dx: float = 0.0
    dy: float = 0.0


@dataclass
class Sprite:
    image_path: str


@dataclass
class Facing:
    """Horizontal sprite direction; Pixel People source art faces right."""

    left: bool = False


@dataclass
class Health:
    current: int
    max: int


@dataclass
class Collider:
    w: float
    h: float
    solid: bool = True  # solid colliders block movement; non-solid only trigger events


@dataclass
class Gravity:
    scale: float = 1.0  # multiplier on config.GRAVITY; 0 to exempt an entity


@dataclass
class Grounded:
    on_ground: bool = False  # written by the collision system, read by input/jump logic


@dataclass
class PlayerControlled:
    move_speed: float
    jump_speed: float


@dataclass
class TopDownControlled:
    move_speed: float  # 4-directional control (no gravity/jump), used in the truck


@dataclass
class MoveTarget:
    x: float
    y: float
    speed: float = 60.0
    arrived: bool = False  # set by move_target_system when within reach of the target


@dataclass
class Customer:
    archetype: str
    patience_max: float
    patience_left: float
    budget: float
    tip_rate: float
    preferred_cuisine: str
    order_recipe: str
    # approaching -> waiting (in line, order not yet taken) -> ordered (order
    # taken, waiting on food) -> served/leaving
    state: str = "approaching"


@dataclass
class Station:
    kind: str  # "grill"/"register", or an ingredient station: "fridge"/"pantry"/"produce"
    recipe_id: str | None = None  # dish currently cooking, or ready dish when prep_left == 0
    prep_left: float = 0.0  # seconds of cooking remaining; 0 with a recipe_id means "ready"
    batch_qty: int = 1  # how many portions of recipe_id this grill is cooking together
    categories: tuple[str, ...] = ()  # ingredient categories an ingredient-station stocks


@dataclass
class Carry:
    items: list = field(default_factory=list)  # plated (finished) dishes ready to serve
    order: str | None = None  # recipe the chef is gathering/cooking for (maybe a batch)
    order_qty: int = 1  # how many portions of `order` are being gathered/cooked together
    gathered: set = field(default_factory=set)  # ingredient ids already picked up for `order`


@dataclass
class Stall:
    supplier_id: str  # which supplier this market stall haggles for
