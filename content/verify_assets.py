"""Verify the food-truck asset + content layer is internally consistent.

Checks, all headless:
  1. Every PNG under game/assets/images/<category>/ has the expected size and RGBA mode.
  2. Every JSON file under content/ parses.
  3. Every `sprite`/`location_tile` path in the JSON resolves to a real PNG.
  4. Every ingredient id referenced by recipes/suppliers exists in ingredients.json.
  5. Every truck/customer/supplier id referenced by levels exists in its catalog.

Exit code 0 = all good; non-zero on the first category of failures.
Run from the repo root:  python content/verify_assets.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
GAME = ROOT / "game"
IMAGES = GAME / "assets" / "images"
CONTENT = ROOT / "content"

EXPECTED_SIZE = {
    "ingredients": (32, 32), "food": (32, 32), "supply": (32, 32),
    "equipment": (32, 32), "tiles": (32, 32), "ui": (16, 16),
    "characters": (48, 48), "buildings": (64, 64), "trucks": (96, 64),
}
VEHICLE_SIZE = {"delivery_van": (48, 32), "cargo_truck": (64, 32)}

errors: list[str] = []


def check_images():
    for cat, size in EXPECTED_SIZE.items():
        for png in sorted((IMAGES / cat).glob("*.png")):
            im = Image.open(png)
            if im.size != size:
                errors.append(f"[size] {png.relative_to(ROOT)} is {im.size}, expected {size}")
            if im.mode != "RGBA":
                errors.append(f"[mode] {png.relative_to(ROOT)} is {im.mode}, expected RGBA")
    for name, size in VEHICLE_SIZE.items():
        png = IMAGES / "vehicles" / f"{name}.png"
        if not png.exists():
            errors.append(f"[missing] {png.relative_to(ROOT)}")
            continue
        im = Image.open(png)
        if im.size != size:
            errors.append(f"[size] {png.relative_to(ROOT)} is {im.size}, expected {size}")


def load(name):
    return json.loads((CONTENT / name).read_text())


def sprite_ok(path: str) -> bool:
    return (GAME / path).exists()


def check_content():
    ingredients = load("ingredients.json")
    recipes = load("recipes.json")
    suppliers = load("suppliers.json")
    trucks = load("trucks.json")
    customers = load("customers.json")
    entities = load("entities.json")

    # sprite paths across every catalog
    for cat_name, catalog in [
        ("ingredients", ingredients), ("recipes", recipes), ("suppliers", suppliers),
        ("trucks", trucks), ("customers", customers), ("entities", entities),
    ]:
        for key, row in catalog.items():
            sp = row.get("sprite")
            if sp and not sprite_ok(sp):
                errors.append(f"[sprite] {cat_name}.{key} -> missing {sp}")

    # recipe ingredient refs
    for rid, r in recipes.items():
        for ing in r["ingredients"]:
            if ing not in ingredients:
                errors.append(f"[recipe] {rid} references unknown ingredient '{ing}'")

    # supplier ingredient refs
    for sid, s in suppliers.items():
        for ing in s["sells"]:
            if ing not in ingredients:
                errors.append(f"[supplier] {sid} sells unknown ingredient '{ing}'")

    # truck unlock chain
    for tid, t in trucks.items():
        uf = t.get("unlocks_from")
        if uf and uf not in trucks:
            errors.append(f"[truck] {tid} unlocks_from unknown truck '{uf}'")

    # levels
    for lvl in sorted((CONTENT / "levels").glob("*.json")):
        d = json.loads(lvl.read_text())
        rel = lvl.relative_to(ROOT)
        if d["truck"] not in trucks:
            errors.append(f"[level] {rel} unknown truck '{d['truck']}'")
        if not sprite_ok(d.get("location_tile", "")):
            errors.append(f"[level] {rel} missing location_tile {d.get('location_tile')}")
        for sup in d.get("unlocked_suppliers", []):
            if sup not in suppliers:
                errors.append(f"[level] {rel} unknown supplier '{sup}'")
        for spawn in d.get("customer_spawns", []):
            if spawn["customer"] not in customers:
                errors.append(f"[level] {rel} unknown customer '{spawn['customer']}'")
        for ing in d.get("seasonal_ingredients", []):
            if ing not in ingredients:
                errors.append(f"[level] {rel} unknown seasonal ingredient '{ing}'")

    return {
        "ingredients": len(ingredients), "recipes": len(recipes),
        "suppliers": len(suppliers), "trucks": len(trucks),
        "customers": len(customers), "entities": len(entities),
    }


if __name__ == "__main__":
    check_images()
    counts = check_content()
    n_png = sum(1 for _ in IMAGES.rglob("*.png"))
    if errors:
        print(f"FAILED with {len(errors)} problem(s):")
        for e in errors:
            print("  " + e)
        sys.exit(1)
    print("OK — assets and content are consistent.")
    print(f"  sprites checked : {n_png} PNGs")
    for k, v in counts.items():
        print(f"  {k:12}: {v}")
