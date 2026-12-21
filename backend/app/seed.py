"""Load restaurants and dishes from the contest dataset.

Idempotent: only rows whose id is not in the database yet are inserted, so it is
safe to run on every startup. Existing rows are never deleted, because carts and
orders will point at them.

Run by hand with:  python -m app.seed
"""

import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import DATA_DIR
from app.models import Dish, Restaurant


def _load(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def seed(db: Session, data_dir: Path = DATA_DIR) -> dict[str, int]:
    restaurants = _load(data_dir / "restaurants.json")
    dishes = _load(data_dir / "dishes.json")

    have_r = set(db.scalars(select(Restaurant.id)))
    have_d = set(db.scalars(select(Dish.id)))

    new_r = [Restaurant(**r) for r in restaurants if r["id"] not in have_r]
    db.add_all(new_r)
    db.flush()  # restaurants must exist before dishes reference them

    new_d = [Dish(**d) for d in dishes if d["id"] not in have_d]
    db.add_all(new_d)
    db.commit()

    return {"restaurants_added": len(new_r), "dishes_added": len(new_d)}


if __name__ == "__main__":
    from app.db import Base, SessionLocal, engine

    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        print(seed(session))
