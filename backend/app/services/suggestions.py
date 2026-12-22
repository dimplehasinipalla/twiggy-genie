"""Quick-start suggestions for the chat, built for one user at one time of day.

Every dish named comes from the catalogue, in the user's city, from an open restaurant, and is
allowed for the user's diet and allergens. A vegetarian never sees "Chicken biryani for two".
The time of day (in IST) picks what fits: breakfast, lunch, evening snacks, dinner or a late bite.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.guardrails import dish_violations
from app.models import User
from app.services.catalog import _catalog
from app.services.preferences import usual_orders

IST = ZoneInfo("Asia/Kolkata")

# (from hour, to hour, meal word, cuisines that suit it)
SLOTS = [
    (5, 11, "breakfast", ["South Indian", "Healthy", "Street Food"]),
    (11, 16, "lunch", ["North Indian", "Biryani", "South Indian", "Healthy", "Chinese"]),
    (16, 19, "evening snack", ["Street Food", "Desserts", "Chinese", "South Indian"]),
    (19, 23, "dinner", ["North Indian", "Biryani", "Chinese", "Seafood", "South Indian"]),
    (23, 29, "late-night bite", ["Street Food", "Chinese", "Desserts", "Biryani"]),  # 23:00-05:00
]


def meal_slot(now: datetime | None = None) -> tuple[str, list[str]]:
    hour = (now or datetime.now(IST)).astimezone(IST).hour
    for start, end, meal, cuisines in SLOTS:
        if start <= hour < end or start <= hour + 24 < end:
            return meal, cuisines
    return SLOTS[-1][2], SLOTS[-1][3]


def _base_name(name: str) -> str:
    return name.split(" (")[0]  # "Paneer Tikka (Large)" -> "Paneer Tikka"


def suggestions_for(db: Session, user: User, now: datetime | None = None, limit: int = 4) -> list[str]:
    meal, cuisines = meal_slot(now)
    safe = [
        (r, d)
        for r in _catalog(db).values()
        if r.city == user.city and r.is_open
        for d in r.dishes
        if not dish_violations(user, d)
    ]
    out: list[str] = []

    usual = next((u for u in usual_orders(db, user).usuals if any(d.allowed for d in u.dishes)), None)
    if usual:
        out.append(f"My usual from {usual.restaurant_name}")

    # The best-rated safe dish of each cuisine that suits this time of day (one per cuisine), then
    # other cuisines, then a second dish from any cuisine if the profile leaves few cuisines.
    by_rating = sorted(safe, key=lambda rd: (-rd[1].rating, rd[1].price))
    others = sorted({r.cuisine for r, _ in safe} - set(cuisines))
    picks: list[str] = []
    for cuisine in cuisines + others:
        name = next((_base_name(d.name) for r, d in by_rating if r.cuisine == cuisine), None)
        if name and name not in picks:
            picks.append(name)
    for _, d in by_rating:
        if _base_name(d.name) not in picks:
            picks.append(_base_name(d.name))
        if len(picks) >= limit:
            break
    for name in picks:
        if len(out) >= limit - 1:
            break
        out.append(f"{name} for {meal}" if len(out) == 0 else f"{name} for two" if len(out) == 1 else name)

    spicy = any(d.spice_level >= 3 and d.price <= user.default_budget for _, d in safe)
    budget = user.default_budget
    out.append(f"Something spicy under Rs {budget} in 30 minutes" if spicy else f"Something light under Rs {budget}")
    return out[:limit]
