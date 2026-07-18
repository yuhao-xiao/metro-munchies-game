# Art Bible — *Rush Hour Kitchen*

The visual design doc for the food-truck supply-chain sim. This is the source of
truth for **how the game looks and why** — the palette, the grid, the shading
rules, and the bar every sprite has to clear. If a new asset doesn't follow the
rules here, it will read as "off" next to the rest of the set, so read this
before adding or editing art.

Every sprite in `assets/images/` is drawn deterministically by
`assets/generate_sprites.py` from the pixel-art primitives in
`pixelart_mcp.canvas`. Nothing here is an AI-image export or a hand-painted
one-off — the whole set is **reproducible from code**, which is the single
biggest reason it stays cohesive. Regenerate everything with:

```bash
python game/assets/generate_sprites.py            # all categories
python game/assets/generate_sprites.py trucks ui  # just some
```

---

## 1. The pitch (what "polished" means here)

Judges look at a hackathon game for ~15 seconds before deciding if it's serious.
Our edge is **cohesion, not fidelity**: a single tuned palette, one lighting
model, and consistent sprite weights across 100+ assets read as far more
"finished" than a pile of higher-res sprites that don't agree with each other.

Three rules carry the whole look:

1. **One palette, everywhere.** Every sprite pulls from the same 44 colors
   (§3). No sprite introduces a new hex value. This is what makes a burger, a
   warehouse, and a UI coin look like they belong in the same game.
2. **One light source.** Top-left key light, bottom-right shadow, on every
   asset (§4). Consistent shading is the difference between "pixel art" and
   "programmer placeholder art."
3. **A dark unifying outline.** Everything sits on `#241820` (a near-black
   plum, never pure `#000000`). Warm-black outlines make the palette feel
   hand-drawn instead of clip-arty.

The theme is **warm, appetizing, daytime street food** — think a sunny food-cart
plaza. Saturated but not neon; cozy, not gritty.

---

## 2. Canvas grid & sprite weights

Sizes are deliberate and tiered by role. Keep to these — mixed resolutions on
one screen is the fastest way to look unpolished.

| Category      | Size (px) | Role on screen                              |
|---------------|-----------|---------------------------------------------|
| `ui/`         | 16×16     | HUD icons, meters, buttons                  |
| `ingredients/`| 32×32     | inventory items, supply contents            |
| `food/`       | 32×32     | finished dishes / order tickets             |
| `supply/`     | 32×32     | crates, boxes, pallets (logistics)          |
| `equipment/`  | 32×32     | grill, fryer, register (truck interior)     |
| `tiles/`      | 32×32     | full-bleed ground, tessellating             |
| `characters/` | 48×48     | player chef + 9 customer archetypes         |
| `buildings/`  | 64×64     | suppliers + warehouse                       |
| `trucks/`     | 96×64     | **hero assets** — 5 cuisines × 2 tiers      |
| `vehicles/`   | 48–64×32  | delivery van, cargo truck                   |

- **Everything is transparent-background** (`#00000000`) except `tiles/`, which
  are full-bleed so they tessellate seamlessly.
- **32 is the workhorse size.** Anything an entity carries, stocks, or cooks is
  32×32 so it drops into an inventory slot 1:1.
- **Pixel density is uniform.** A 64×64 building has the same apparent
  "chunkiness" as a 32×32 crate — we scale the *canvas*, not the pixel size.
  Never anti-alias; never use sub-pixel detail that fights the grid.

---

## 3. The master palette (44 colors)

Defined once at the top of `generate_sprites.py`. **Do not add colors** — if a
new sprite seems to need one, it almost always wants an existing neighbor.

**Structural**
| Name | Hex | Use |
|------|-----|-----|
| `OUTLINE` | `#241820` | every outline, darkest shadow |
| `DARK` | `#3d2b33` | deep interior shadow |
| `NIGHT` | `#2b2f45` | glass, screens, dark cloth |

**Neutrals / paper**
`WHITE #fbf3e0` · `CREAM #f0e0bd` · `CREAM_D #d8c299` — warm off-whites, never
pure `#ffffff` (only used as a rare specular spark).

**Bread / warm browns** — the "appetizing" core of the set
`BUN_L #f3ca8c` · `BUN #e2a75a` · `BUN_D #b97a30` ·
`BROWN_L #b17d43` · `BROWN #8a5a2b` · `BROWN_D #5c3a19`

**Proteins**
`PATTY_L #9c5a34` · `PATTY #7c4326` · `PATTY_D #552812` · `PINK #e58fa0`

**Yellows / gold** (cheese, coins, fries, awnings)
`YELLOW #ffd94d` · `YELLOW_D #e0a11e` · `GOLD #f0a830` · `CHEESE #f5b83c`

**Reds** (tomato, trucks, signage)
`RED_L #ea6151` · `RED #d23a2c` · `RED_D #9e2117`

**Greens** (produce, "fresh", go-signals)
`GREEN_L #7dcb70` · `GREEN #4fa845` · `GREEN_D #2f6b2c`

**Cool / metal** (equipment, glass, wheels)
`STEEL #aeb6c2` · `STEEL_D #7c8494` · `GRAY_L #c4c9d2` · `GRAY #8a8f99` · `GRAY_D #565b66`

**Blues** (drinks, ice, signage, sky accents)
`BLUE_L #6fb4e6` · `BLUE #3a86c8` · `BLUE_D #274b7a`

**Skin** (three tones, mix freely across customers)
`SKIN_L #f6cda6` · `SKIN #e8b088` · `SKIN_D #c78a5e`

**Accents** `PURPLE #8e5ea8` · `PURPLE_D #5e3a73` · `ORANGE #e8792f` ·
`ORANGE_L #f59a52` · `COFFEE #5a3826` · `COFFEE_L #7c4a30` · `TEAL #3fb0a0`

### Semantic color language

Color carries gameplay meaning — keep it consistent so players read state at a
glance:

- **Green = fresh / good / go** (freshness meter full, checkmark, "in stock").
- **Yellow = warning / caution** (low-stock triangle, timers running down).
- **Red = bad / urgent / stop** (spoiled, minus/remove, order expiring).
- **Gold = money / reward** (coins, cash, tier-2 upgrade trim).
- **Blue = cold-chain** (fridge, ice, drinks, dairy) — the one "cool" family in
  a warm set, so cold things pop.

---

## 4. Lighting & shading model

One rule, applied everywhere, is what sells the whole set as intentional.

- **Key light: top-left. Shadow: bottom-right.** Highlights (`_L` colors) go on
  top-left facets; base tone in the middle; the `_D` color on the bottom-right.
- **Three tones per material, max.** base + light + dark. More than three reads
  as noise at this scale. The palette is deliberately built in `_L / base / _D`
  triples so you can shade any material without picking a new color.
- **Outline everything with `OUTLINE`**, not with the material's own dark. The
  shared warm-black outline is the connective tissue of the set.
- **Contact shadow under hero objects.** Trucks sit on a 1px
  `#0000004d` ellipse; buildings/characters imply ground contact with a dark
  base row. Grounding a sprite is worth ten pixels of interior detail.
- **Specular sparks are rare and small.** A single `WHITE` or `#ffffff` pixel on
  glass, a coin, or an egg yolk. One or two per sprite, never a cluster.
- **Rounded corners for a soft, foody feel.** `rounded_rect()` knocks out the 4
  corner pixels — use it for packaging, cups, UI chips. Hard 90° corners are
  reserved for industrial things (crates, warehouse, equipment) where "hard"
  is the point.

---

## 5. Asset inventory (~106 sprites)

The set is intentionally broad so the game world feels populated, not the two or
three sprites a rushed hackathon entry ships with.

- **`trucks/` (10) — the hero assets.** 5 cuisines (burger, taco, coffee,
  noodle, dessert) × 2 upgrade tiers. Each shares one `truck_base` silhouette —
  box body, angled cab, striped awning, serving window, menu board, chunky
  wheels — and differs by **body color + trim + a menu emblem**. Tier-2 adds a
  gold underglow, roof lights, and a headlight spark to read as "upgraded" at a
  glance. This is what a judge sees first; it's the most detailed asset.
- **`characters/` (10).** One `person` builder → a chef player (chef's hat +
  apron) and 9 customer archetypes (business, student, tourist, family, foodie,
  senior, kid, construction, cyclist), varied only by shirt/pants/hair/skin +
  one accessory (tie, cap, camera, glasses, hi-vis vest, beanie). Cheap to add
  more; guarantees they all match.
- **`buildings/` (8).** Suppliers (produce farm, butcher, bakery, dairy,
  wholesale market, coffee roaster, drink distributor) + the warehouse. Suppliers
  share a `building_base` (walls, pitched roof, door, two windows) and a white
  sign with a category emblem, so the supply network reads as one system. The
  warehouse is deliberately off-model (industrial steel, roller door) to signal
  "this is the hub, not a shop."
- **`food/` (20)** finished dishes · **`ingredients/` (23)** raw components ·
  **`supply/` (6)** crates/boxes/pallets · **`equipment/` (6)** truck interior ·
  **`tiles/` (7)** ground · **`ui/` (14)** HUD · **`vehicles/` (2)** logistics.

Content data in `content/` references these by path (see `content/entities.json`,
`content/levels/`). `AssetStore` caches by path — there's no manifest to keep in
sync.

### Legacy demo sprites — flagged for deletion

`images/player.png`, `images/enemy_slime.png`, `images/coin.png`, and
`images/tile_ground.png` are leftovers from the removed platformer demo. They are
**not** part of this palette or theme and nothing in `content/` references them.
Delete them before the demo build so no off-model art can leak on screen. (Left
in place for now only so this doc can name them explicitly.)

---

## 6. Adding a new asset — the checklist

Follow `docs/ARCHITECTURE.md`'s "new asset" recipe, plus these art rules:

1. **Write a builder function** in the right section of `generate_sprites.py`
   (`ing_*`, `food_*`, `bld_*`, …) and register it in that section's dict. Draw
   with the shared helpers (`rect`, `disc`, `ellipse`, `rounded_rect`, `tri`,
   `polyfill`, `line`, `px`) — never hardcode a hex; use a palette constant.
2. **Match the category's canvas size** (§2) and keep the background
   transparent (tiles excepted).
3. **Shade top-left light / bottom-right dark**, three tones max, `OUTLINE`
   around the silhouette (§4).
4. **Reuse a base builder** if one exists — new supplier → `building_base`; new
   customer → `make_customer(...)`; new truck → `make_truck(...)`. Reuse is why
   the set is cohesive *and* why it was cheap to make this large.
5. **Regenerate and eyeball it beside its neighbors.** Run the generator for
   just that category and open the folder — a sprite that pops out as brighter,
   flatter, or higher-detail than its siblings needs to come back to the mean.
6. **Reference it from data**, not code — a path in `content/entities.json` or a
   level JSON. Then `AssetStore` picks it up automatically.

---

## 7. Polish backlog (to stand out further)

Current set is cohesive and complete enough to ship. Highest-leverage additions,
in priority order:

1. **Directional character frames** (down/up/left/right) + a 2-frame walk cycle.
   Movement is where a static-sprite game looks cheap fastest. The `person`
   builder makes this systematic rather than hand-drawn.
2. **Freshness/spoilage states** for `food/` and `ingredients/` — a fresh vs.
   wilted variant (shift toward `GREEN_D`/`BROWN_D`, add flies). Turns a static
   inventory into a visible mechanic; strong demo moment.
3. **Truck serving animation** — awning-light blink + a "steam" puff on order
   complete. Cheap, and it's on the hero asset the judges stare at.
4. **A single title/logo sprite** in the master palette. First thing on screen;
   currently missing.
5. **Day/night & weather tints** — the level JSON already carries `season` and
   `weather` (`content/levels/day_01.json`); a global palette-shift LUT (warm
   noon → orange dusk → blue rain) makes levels feel distinct with zero new
   sprites. Best effort-to-wow ratio in this list.

Keep every addition inside the 44-color palette and the one-light rule. The
constraint *is* the polish.
