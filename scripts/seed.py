"""Idempotent database seeder for Twiggy Genie (restaurants + dishes from JSON only).

Run from repo root:
    .venv/Scripts/python.exe scripts/seed.py
    .venv/Scripts/python.exe scripts/seed.py --dry-run

Uses INSERT ... ON CONFLICT (id) DO UPDATE on `restaurants` and `dishes` ONLY.
Never truncates or deletes `users`, `api_tokens`, `cart_items`,
`order_confirmations`, `orders`, or `order_items`.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy.dialects.postgresql import insert as pg_insert  # noqa: E402

from app.config import DATA_DIR  # noqa: E402
from app.db import dispose_engine, get_session_factory  # noqa: E402
from app.models import Dish, Restaurant  # noqa: E402
from app.policy import sanitize_description  # noqa: E402


def load_seed_payloads(
    data_dir: Path = DATA_DIR,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    with (data_dir / "restaurants.json").open(encoding="utf-8") as f:
        raw_restaurants = json.load(f)
    with (data_dir / "dishes.json").open(encoding="utf-8") as f:
        raw_dishes = json.load(f)

    restaurants: list[dict[str, Any]] = []
    for r in raw_restaurants:
        clean_desc, has_inj = sanitize_description(r["description"])
        restaurants.append(
            {
                "id": r["id"],
                "name": r["name"],
                "city": r["city"],
                "cuisine": r["cuisine"],
                "description_raw": r["description"],
                "description_clean": clean_desc,
                "has_injection_flag": has_inj,
                "lat": float(r["lat"]),
                "lng": float(r["lng"]),
                "rating": float(r["rating"]),
                "open_hours": r["open_hours"],
                "is_open": bool(r["is_open"]),
                "price_band": int(r["price_band"]),
            }
        )

    dishes: list[dict[str, Any]] = []
    for d in raw_dishes:
        dishes.append(
            {
                "id": d["id"],
                "restaurant_id": d["restaurant_id"],
                "name": d["name"],
                "veg_type": d["veg_type"],
                "jain_friendly": bool(d["jain_friendly"]),
                "spice_level": int(d["spice_level"]),
                "allergens": list(d["allergens"]),
                "price": int(d["price"]),
                "prep_minutes": int(d["prep_minutes"]),
                "rating": float(d["rating"]),
            }
        )

    return restaurants, dishes


async def seed_database(batch_size: int = 500) -> tuple[int, int, list[str]]:
    restaurants, dishes = load_seed_payloads()
    flagged_ids = [r["id"] for r in restaurants if r["has_injection_flag"]]

    factory = get_session_factory()
    async with factory() as session:
        async with session.begin():
            rest_stmt = pg_insert(Restaurant).values(restaurants)
            rest_update_cols = {
                col.name: getattr(rest_stmt.excluded, col.name)
                for col in Restaurant.__table__.columns
                if col.name != "id"
            }
            await session.execute(
                rest_stmt.on_conflict_do_update(
                    index_elements=[Restaurant.__table__.c.id],
                    set_=rest_update_cols,
                )
            )

            for i in range(0, len(dishes), batch_size):
                chunk = dishes[i : i + batch_size]
                dish_stmt = pg_insert(Dish).values(chunk)
                dish_update_cols = {
                    col.name: getattr(dish_stmt.excluded, col.name)
                    for col in Dish.__table__.columns
                    if col.name != "id"
                }
                await session.execute(
                    dish_stmt.on_conflict_do_update(
                        index_elements=[Dish.__table__.c.id],
                        set_=dish_update_cols,
                    )
                )

    await dispose_engine()
    return len(restaurants), len(dishes), flagged_ids


def main() -> None:
    parser = argparse.ArgumentParser(description="Idempotently seed Twiggy Genie DB.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate JSON payloads and sanitizer flags without touching Postgres.",
    )
    args = parser.parse_args()

    if args.dry_run:
        restaurants, dishes = load_seed_payloads()
        flagged = [r["id"] for r in restaurants if r["has_injection_flag"]]
        print(
            f"[dry-run] restaurants={len(restaurants)} dishes={len(dishes)} "
            f"flagged_injections={len(flagged)} ids={flagged}"
        )
        return

    rest_count, dish_count, flagged = asyncio.run(seed_database())
    print(
        f"Seeded restaurants={rest_count} dishes={dish_count} "
        f"flagged_injections={len(flagged)} ids={flagged}"
    )


if __name__ == "__main__":
    main()
