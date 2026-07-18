# Design Document — *Rush Hour Kitchen*

A NYC food-truck sim built on the engine in `game/engine/`. You run one
truck in a city full of hungry customers and competing trucks: cook fast,
haggle well, keep your supply chain from bleeding you dry, and park where
the money is. This doc exists to answer one question — **how do assets get
made for this game, and why that process is the right one for what the game
is** — using the mechanics as the reason each asset category exists.
`game/assets/ART_BIBLE.md` is the detailed technical spec (palette, canvas
sizes, lighting rules); this doc is the layer above it that connects *game
concept* to *what has to be drawn and why*.

---

## 1. The pitch, in one paragraph

You're a food-truck operator, not a shop owner. Nothing pins you to one
spot: you negotiate with suppliers over cost, quantity, and lead time;
you negotiate with each customer over price against their patience and
budget; and you choose where to park, because a plaza, a lunch-rush
sidewalk, and a festival market stall each pull a different crowd and sit
near different suppliers — and rival trucks are fighting you for the good
ones. Every asset in the game exists to make one of those three pressures
(supply chain, customer, location/competition) *readable at a glance*,
because the game is played at rush-hour speed with no pause menus.

---

## 2. Art style

**Warm, appetizing, daytime NYC street food** — a sunny food-cart plaza,
not a gritty city. Saturated but not neon; cozy and inviting even when the
gameplay pressure (a countdown, a low-stock warning) is stressful. The style
has to carry three things at once: it has to look *appetizing* (this is a
food game — the food has to be the best-looking thing on screen), it has to
stay *legible under pressure* (patience timers and price offers read at a
glance, mid-rush), and it has to look *cohesive across 100+ sprites* made by
a generator rather than a single illustrator's hand.

- **Pixel art, one consistent grid.** Everything is tiered by role — 16px
  HUD icons up to 96×64 hero trucks — with uniform pixel density across
  tiers (a 64×64 building reads at the same "chunkiness" as a 32×32 crate;
  the canvas scales, not the pixel size). Mixed resolutions on one screen is
  the single fastest way a pixel-art game looks unpolished, so this is
  enforced, not just preferred.
- **One 44-color palette, shared by every sprite.** Warm bread-browns and
  golds as the "appetizing" core (buns, coins, awnings), a cool blue family
  reserved for cold-chain items (drinks, dairy, ice) so it pops against the
  warm majority, plus proteins, produce greens, and signage reds. No sprite
  introduces a new hex value — a new sprite that seems to need one almost
  always wants an existing neighbor instead. This is what makes a burger, a
  supplier building, and a HUD coin look like they were made for the same
  game.
- **One light source, everywhere.** Key light top-left, shadow bottom-right,
  three tones per material max (base + a `_L` highlight + a `_D` shadow).
  Consistent shading is the difference between "pixel art" and
  "programmer placeholder art," and it's applied with zero exceptions.
- **A dark warm-black outline unifies everything.** Every sprite sits on
  `#241820` — near-black plum, never pure black — which makes the palette
  feel hand-drawn rather than clip-art-flat, and gives every asset category
  in §3 a shared edge to sit against on screen.
- **Color carries gameplay meaning, not just mood.** Green = fresh/good/go,
  yellow = caution, red = bad/urgent/stop, gold = money, blue = cold-chain.
  This is what lets a negotiation offer, a spoiling ingredient, and a
  contested location all be read correctly in a fraction of a second — the
  palette isn't just pretty, it's a second, wordless UI layer that every new
  mechanic in §4 gets to reuse for free.
- **Rounded vs. hard edges mean something.** Soft, rounded corners for foody
  packaging and UI chips (cups, containers); hard 90° corners reserved for
  industrial things — crates, the warehouse, equipment — where "hard" is
  deliberately the point.

The exact hex values, canvas sizes, and shading recipe live in
`game/assets/ART_BIBLE.md` §2–§4 — that's the file to open when actually
drawing something. This section is the "why it looks like this," not the
lookup table.

---

## 4. Why the art has to be generated, not drawn

The whole asset set — currently ~106 sprites across 10 categories — is
produced by one deterministic script, `game/assets/generate_sprites.py`,
which draws every sprite from primitive ops (`rect`, `disc`, `ellipse`,
`rounded_rect`, `line`, `polyfill`) in `pixelart_mcp/canvas.py`. Nothing is
hand-painted or AI-image-generated. This isn't a workflow convenience, it's
load-bearing for the design:

- **Cohesion at scale beats fidelity.** A player reading a customer's
  patience, a supplier's reliability, and a rival's location all in the same
  glance needs every one of those signals drawn in the same visual language.
  One palette + one lighting model, enforced by code rather than by an
  artist's eye across 100+ assets, is the only way that stays true as the
  set grows with new mechanics (negotiation UI, locations, rivals).
  `ART_BIBLE.md` §1 calls this "cohesion, not fidelity" — it's the central
  bet of the whole art direction.
- **New mechanics mean new asset categories, cheaply.** Every mechanic this
  design adds (negotiation, mobility, competition) needs new sprites before
  it can ship. A generator with reusable base builders
  (`make_truck(...)`, `make_customer(...)`, `building_base`, a ground-tile
  builder) means a new rival truck, a new location tile, or a new
  negotiation icon is a builder function reusing an existing silhouette —
  not a new asset commissioned from scratch. That's what keeps adding
  systems cheap on the art side too, not just the code side.
- **Content stays data, art stays code, and the two meet in `content/*.json`.**
  A supplier, customer, dish, or (future) location is a JSON entry with a
  sprite path (per `docs/ARCHITECTURE.md`'s "content is data" principle).
  `AssetStore` loads by path with no manifest. This means design changes
  (add a customer archetype, add a location) and art changes (draw its
  sprite) are two independent, small diffs — never one tangled change.

---

## 3. Asset categories, mapped to what they communicate

`ART_BIBLE.md` §2 fixes the fixed canvas grid (16/32/48/64/96px tiers) and
§3–§4 fix the palette and lighting. What follows is *why* each category
exists in terms of this game's three pressures — use this to decide which
category a new asset belongs to, then follow `ART_BIBLE.md`'s technical
rules to actually draw it.

| Category | Size | Pressure it serves |
|---|---|---|
| `trucks/` | 96×64 | **You.** The hero asset — 5 cuisines × 2 tiers, one shared silhouette + color/emblem/tier trim. This is what a player (and a judge) looks at most; it's also what a rival truck (§ below) will reuse, so it has to be a clean, reusable base. |
| `characters/` | 48×48 | **Customers.** One `person` builder → the player chef + 9 customer archetypes, varied only by shirt/hair/skin/accessory. Uniform build is what lets a player learn "this silhouette = this customer type = this budget/patience profile" instantly. |
| `buildings/` | 64×64 | **Suppliers.** Shared `building_base` + a category emblem sign, so the supply network reads as one connected system rather than 7 unrelated shop fronts. The warehouse is deliberately off-model (steel, roller door) to signal "hub, not a shop" — the one intentional exception. |
| `tiles/` | 32×32, full-bleed | **Location.** Ground tiles (`plaza`, `sidewalk`, `market_stall`, `parking_spot`, …) are what makes each location visually distinct at a glance before a single customer or supplier is drawn on top — this is the category the mobility mechanic (§4) leans on hardest. |
| `ingredients/`, `supply/` | 32×32 | **Supply chain.** What you're buying, negotiating over, and carrying between locations. 32px is the shared "inventory slot" size across every category that stocks or moves goods. |
| `food/` | 32×32 | **The sale.** Finished dishes / order tickets — what a negotiation is ultimately about. |
| `ui/` | 16×16 | **State, at a glance.** Meters, warnings, checkmarks — the smallest, highest-frequency-read category, and the one that will grow the most from negotiation/reputation/location mechanics (§4). |
| `vehicles/` | 48–64×32 | **Logistics.** Delivery vans/cargo trucks — the supplier side's version of "a truck," visually distinct from the hero trucks so the two roles (you vs. your supply chain) never get confused. |

---

## 4. Asset needs the new mechanics create

The current set covers serving and stocking. Three planned mechanics each
imply new assets, all buildable with existing base builders — nothing here
needs a new canvas size, a new palette entry, or a new lighting rule:

- **Customer/supplier negotiation** needs `ui/` additions: a price dial or
  offer slider, a "deal accepted" / "customer walked" pair, a
  reputation badge. These follow `ART_BIBLE.md`'s semantic color language
  directly — green for a favorable offer or high reputation, yellow for a
  borderline one, red for a rejected/expired one — so the negotiation UI is
  legible without new visual rules, just new applications of the existing
  ones.
- **Location & mobility** needs new `tiles/` entries (one per named spot —
  a construction-corner tile, a park-entrance tile, …) built from the same
  ground-tile treatment as the existing set, plus a small `ui/` set for a
  location-picker (a map pin or spot icon, colored by contested/uncontested
  using the same green/yellow/red language) and a "moving" state for the
  truck sprite (reuse `make_truck`, don't build a new one).
- **Competitive market** needs rival trucks, which are **not** a new
  category — they're `make_truck(...)` calls with new body colors/emblems,
  exactly like tier-2 variants today, so a rival reads as "a real truck"
  rather than a flat placeholder. A small `ui/` icon for "spot contested by
  a rival" completes it.

None of this should pull in a new artist workflow, an external image
import, or a new drawing primitive — if a new asset seems to need one, it's
a signal the request wants an existing category or base builder it hasn't
been mapped to yet, per §3 above.

---

## 5. Workflow for adding an asset

1. **Start from the mechanic, not the picture.** Identify which pressure
   (supply chain / customer / location-competition) the new content serves,
   which sends you to the matching category in §3.
2. **Add the content entry first.** A new customer, supplier, dish, or
   location is a `content/*.json` entry with a sprite/tile path before any
   art exists — the schema is the spec for what the art needs to convey
   (budget tier → visual polish level, cuisine → emblem, etc).
3. **Write a builder function**, not a one-off image, in the matching
   section of `generate_sprites.py` (`ing_*`, `food_*`, `bld_*`, `ui_*`, a
   tile builder, …), registered in that section's dict. Reuse a base
   builder (`make_truck`, `make_customer`, `building_base`, the ground-tile
   pattern) whenever the new asset is a variant of something that already
   exists — which, per §4, almost everything new here is.
4. **Match canvas size and palette exactly** (`ART_BIBLE.md` §2–§3): no new
   hex values, no off-grid dimensions, transparent background except tiles.
5. **Shade with the one-light rule** (`ART_BIBLE.md` §4): top-left highlight,
   bottom-right shadow, three tones max, `OUTLINE` around the silhouette.
   Apply the semantic color language (§3 of `ART_BIBLE.md`) if the asset
   communicates game state (favorable/unfavorable, fresh/spoiled,
   contested/open).
6. **Regenerate and eyeball it next to its category siblings**
   (`python game/assets/generate_sprites.py <category>`) before wiring it
   up — a sprite that reads brighter, flatter, or more detailed than its
   neighbors gets pulled back to the mean, not shipped as-is.
7. **Reference it from `content/`, never from Python.** Once generated, the
   only place the path should appear is the JSON entry that needed it.
   `AssetStore` picks it up automatically — there's no manifest to update.

Follow `ART_BIBLE.md`'s full checklist (§6 there) for the mechanical
how-to; this workflow is the layer above it that makes sure a new asset
only gets built once its reason (which mechanic, which pressure) is clear.
