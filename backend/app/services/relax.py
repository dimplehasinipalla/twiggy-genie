"""Constraint relaxation: when a search finds nothing, work out the nearest real alternatives.

Hard rules are never relaxed. Only dishes that already pass them are candidates:
    allergens and diet (guardrails.dish_violations), veg_only, open restaurants, the user's city.

Soft preferences may be relaxed, but only with the user's permission. Genie shows the options
and asks, and its OrderGate refuses to add a relaxed dish in the same turn:
    budget (max_price), delivery time (max_eta_minutes), spice (min_spice / max_spice),
    cuisine, the dish asked for (query), minimum rating.

Each option "keeps" one preference exactly and gets as close as it can on the rest. A final
"best overall" option is the dish that misses all of them by the least. Every number comes
from the catalogue; nothing is estimated.
"""

from dataclasses import dataclass

from app.commerce_schemas import Alternative, Relaxed
from app.geo import eta_minutes, haversine_km
from app.guardrails import dish_violations

NEVER_RELAXED = ["allergens", "diet", "closed restaurants", "delivery city"]


@dataclass
class Soft:
    query_tokens: list[str]
    query: str | None
    cuisine: str | None
    max_price: int | None
    max_eta_minutes: int | None
    min_spice: int | None
    max_spice: int | None
    min_rating: float | None

    def given(self) -> list[str]:
        names = []
        if self.max_price is not None:
            names.append("budget")
        if self.max_eta_minutes is not None:
            names.append("delivery time")
        if self.min_spice is not None or self.max_spice is not None:
            names.append("spice level")
        if self.cuisine:
            names.append("cuisine")
        if self.query_tokens:
            names.append("dish")
        if self.min_rating is not None:
            names.append("rating")
        return names


@dataclass
class _Candidate:
    restaurant: object
    dish: object
    eta: int
    misses: dict[str, float]  # preference -> how far off (0 = kept), comparable across preferences

    @property
    def total(self) -> float:
        return sum(self.misses.values())


def _misses(soft: Soft, r, d, eta: int, matches) -> dict[str, float]:
    m: dict[str, float] = {}
    if soft.max_price is not None:
        m["budget"] = max(0, d.price - soft.max_price) / max(soft.max_price, 1)
    if soft.max_eta_minutes is not None:
        m["delivery time"] = max(0, eta - soft.max_eta_minutes) / soft.max_eta_minutes
    if soft.min_spice is not None or soft.max_spice is not None:
        low = max(0, (soft.min_spice or 0) - d.spice_level)
        high = max(0, d.spice_level - soft.max_spice) if soft.max_spice is not None else 0
        m["spice level"] = (low + high) / 2
    if soft.cuisine:
        m["cuisine"] = 0.0 if soft.cuisine.lower() in r.cuisine.lower() else 1.0
    if soft.query_tokens:
        m["dish"] = 0.0 if matches(soft.query_tokens, f"{r.name} {r.cuisine} {d.name}".lower()) else 1.0
    if soft.min_rating is not None:
        m["rating"] = max(0.0, soft.min_rating - r.rating) / 0.5
    return m


def _asked(soft: Soft, name: str) -> str:
    if name == "budget":
        return f"up to Rs {soft.max_price}"
    if name == "delivery time":
        return f"within {soft.max_eta_minutes} min"
    if name == "spice level":
        if soft.min_spice is not None and soft.max_spice is not None:
            return f"spice {soft.min_spice}-{soft.max_spice}"
        return f"spice {soft.min_spice}+" if soft.min_spice is not None else f"spice up to {soft.max_spice}"
    if name == "cuisine":
        return soft.cuisine or ""
    if name == "dish":
        return soft.query or ""
    return f"rated {soft.min_rating}+"


def _actual(c: _Candidate, name: str) -> str:
    return {
        "budget": f"Rs {c.dish.price}",
        "delivery time": f"{c.eta} min",
        "spice level": f"spice {c.dish.spice_level}",
        "cuisine": c.restaurant.cuisine,
        "dish": c.dish.name,
        "rating": f"rated {c.restaurant.rating}",
    }[name]


def alternatives(
    restaurants, user, soft: Soft, veg_only: bool, matches, limit: int = 4
) -> tuple[list[Alternative], list[str]]:
    """(up to `limit` real options, preferences no safe dish can meet) for a search that found nothing."""
    given = soft.given()
    if not given:
        return [], []  # only hard rules were in play: there is nothing we may relax

    pool: list[_Candidate] = []
    for r in restaurants:
        if r.city != user.city or not r.is_open:
            continue
        distance = haversine_km(user.lat, user.lng, r.lat, r.lng)
        for d in r.dishes:
            if dish_violations(user, d) or (veg_only and d.veg_type != "veg"):
                continue  # hard rules: never a candidate
            eta = eta_minutes(d.prep_minutes, distance)
            pool.append(_Candidate(r, d, eta, _misses(soft, r, d, eta, matches)))
    if not pool:
        return [], []
    # A preference no safe dish in the city meets, even with everything else relaxed.
    cannot_be_met = [n for n in given if all(c.misses[n] > 0 for c in pool)]

    def rank(c: _Candidate):
        return (c.total, sum(v > 0 for v in c.misses.values()), -c.dish.rating, c.eta, c.dish.price)

    # Best overall first. Then, for each preference the best option gives up, the best dish that
    # keeps it ("Keep your budget"), or, if no dish can, the one that comes closest ("Closest to
    # your delivery time"). Every option is then a real trade-off the user can choose between.
    best = min(pool, key=rank)
    chosen = {best.dish.id}
    picks: list[tuple[str, _Candidate]] = []
    for name in given:
        if best.misses[name] == 0:
            continue  # the best option already keeps it
        if name in cannot_be_met:
            if name in ("cuisine", "dish"):
                continue  # there is no "close" cuisine or dish
            label = f"Closest to your {name}"
            closer = [c for c in pool if c.misses[name] < best.misses[name] and c.dish.id not in chosen]
            if not closer:
                continue  # the best option is already as close as anything gets
            pick = min(closer, key=lambda c: (c.misses[name], rank(c)))
        else:
            label = f"Keep your {name}"
            pick = min((c for c in pool if c.misses[name] == 0 and c.dish.id not in chosen), key=rank, default=None)
            if pick is None:
                continue
        chosen.add(pick.dish.id)
        picks.append((label, pick))
    picks = picks[: limit - 1] + [("Best overall match", best)]

    options: list[Alternative] = []
    for label, c in picks:
        option = Alternative(
            option=len(options) + 1,
            label=label,
            dish_id=c.dish.id,
            dish_name=c.dish.name,
            restaurant_id=c.restaurant.id,
            restaurant_name=c.restaurant.name,
            cuisine=c.restaurant.cuisine,
            price=c.dish.price,
            eta_minutes=c.eta,
            spice_level=c.dish.spice_level,
            rating=c.dish.rating,
            kept=[n for n in given if c.misses[n] == 0],
            relaxed=[
                Relaxed(preference=n, asked=_asked(soft, n), actual=_actual(c, n)) for n in given if c.misses[n] > 0
            ],
        )
        options.append(option)
    return options, cannot_be_met
