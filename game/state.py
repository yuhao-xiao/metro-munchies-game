"""Cross-scene run state — one plain dataclass threaded through every scene.

`Game` holds only pygame globals (screen, clock, assets); the campaign's mutable
state (cash, inventory, which day, where the truck is parked) lives here and is
passed to each Scene's constructor. Plain data only — logic that reads/writes it
lives in service_logic.py / negotiation.py / the scenes, per ARCHITECTURE.
"""

from dataclasses import dataclass, field


@dataclass
class StockLot:
    """A quantity of one ingredient bought together, aging together for spoilage."""

    ingredient: str
    qty: int
    days_left: int  # shelf life remaining; a lot at 0 spoils on the next day-advance


@dataclass
class Delivery:
    """A supplier order in transit, arriving after its supplier's lead time."""

    ingredient: str
    qty: int
    days_left: int  # days until it lands in inventory
    shelf_life_days: int  # the lot's shelf life once it arrives


@dataclass
class DayTraffic:
    """One simulated day of pedestrian flow, produced by traffic.simulate_day.

    Plain data (per ARCHITECTURE): the sim writes it, the review UI reads it, and
    the demand coupling reads location_foot. flows is directed per edge per bucket.
    """

    day: int
    weather: str  # "sunny" | "cloudy" | "rain"
    # Resolved timed city events. Each record has a stable id, type, map
    # position/radius, absolute start/end campaign minutes, and player-facing copy.
    events: list
    # flows[bucket][edge_index] = [forward_count, reverse_count]
    flows: list
    # neighborhood id -> {"total": f, "window": legacy lunch slice, "by_bucket": [96 floats]}
    # (a free-form spot's own foot traffic is derived from `flows` on demand)
    hood_foot: dict


@dataclass
class RunState:
    day: int = 1
    # Player-selected service window. Times are minutes after local midnight;
    # duration is changed in 30-minute steps and may carry into the next day.
    work_start_min: int = 11 * 60
    work_duration_min: int = 10 * 60
    cash: float = 200.0
    reputation: float = 3.0  # 0..5 stars, nudged by served/lost customers
    truck_id: str = "truck_burger"
    # where the truck is parked: a free-form (x, y) point snapped onto the street
    # graph, in map-image world coords. None until the player parks the first day.
    park_pos: tuple | None = None
    # ingredient id -> list of lots (multiple lots age independently)
    inventory: dict[str, list[StockLot]] = field(default_factory=dict)
    pending_deliveries: list[Delivery] = field(default_factory=list)
    # supplier id -> relationship score (0..100). Starts neutral when absent.
    # SupplyScene updates this after deals/walk-aways; negotiation.py interprets it.
    supplier_relationships: dict[str, float] = field(default_factory=dict)
    # per-day tallies, reset each ServiceScene and read by DaySummaryScene
    today: dict = field(default_factory=lambda: {"revenue": 0.0, "tips": 0.0, "served": 0, "lost": 0})
    seed: int = 1234
    # simulated pedestrian flow, filled organically as days are played (day -> DayTraffic).
    # Empty on day 1; ensure_history() appends the current day and prunes to ~10 days.
    traffic_history: dict[int, "DayTraffic"] = field(default_factory=dict)

    # ---- convenience read helpers (no mutation) ----
    def qty(self, ingredient: str) -> int:
        return sum(lot.qty for lot in self.inventory.get(ingredient, []))

    def qty_incl_pending(self, ingredient: str) -> int:
        """On-hand qty plus anything still in transit — "overall stock", i.e.
        what you've committed to owning. Used by SupplyScene's stock dock; the
        rush only cares about `qty()` since a delivery en route can't be cooked."""
        pending = sum(d.qty for d in self.pending_deliveries if d.ingredient == ingredient)
        return self.qty(ingredient) + pending
