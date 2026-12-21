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
from app.models import Dish, Restaurant, User
from app.profiles import CITY_CENTRES
from app.security import hash_password

# Public demo logins, listed in the README so reviewers can sign in. They hold no real data.
DEMO_PASSWORD = "twiggy-demo-2026"
DEMO_USERS = [
    {
        "email": "demo.veg@twiggy.test",
        "name": "Asha (demo)",
        "city": "Bengaluru",
        "diet": "veg",
        "allergens": ["peanut"],
        "default_budget": 400,
        "address": "12 MG Road, Bengaluru",
    },
    {
        "email": "demo.nonveg@twiggy.test",
        "name": "Rahul (demo)",
        "city": "Mumbai",
        "diet": "nonveg",
        "allergens": ["shellfish"],
        "default_budget": 600,
        "address": "5 Linking Road, Bandra, Mumbai",
    },
]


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

    have_u = set(db.scalars(select(User.email)))
    new_u = [
        User(
            **u,
            password_hash=hash_password(DEMO_PASSWORD),
            lat=CITY_CENTRES[u["city"]][0],
            lng=CITY_CENTRES[u["city"]][1],
        )
        for u in DEMO_USERS
        if u["email"] not in have_u
    ]
    db.add_all(new_u)
    db.commit()

    return {"restaurants_added": len(new_r), "dishes_added": len(new_d), "demo_users_added": len(new_u)}


if __name__ == "__main__":
    from app.db import Base, SessionLocal, engine

    Base.metadata.create_all(engine)
    with SessionLocal() as session:
        print(seed(session))
