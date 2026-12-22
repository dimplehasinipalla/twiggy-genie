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

    # Options, most useful first; each is a different dish and a real trade-off:
    #   1. Within budget, slower delivery: keeps every preference but the delivery time.
    #   2. "Keep your X": for each preference the best match gives up, the best dish that keeps it,
    #      or, if no dish can, the one that comes closest ("Closest to your delivery time").
    #   3. Cheapest and fastest: what the user can have for the least money, or soonest.
    # The best overall match always comes last. Only `limit` options are shown.
    best = min(pool, key=rank)
    chosen = {best.dish.id}
    picks: list[tuple[str, _Candidate]] = []

    def take(label: str, c: _Candidate | None) -> None:
        if c is not None and c.dish.id not in chosen:
            chosen.add(c.dish.id)
            picks.append((label, c))

    def only_misses(c: _Candidate, name: str) -> bool:
        return c.misses[name] > 0 and all(v == 0 for n, v in c.misses.items() if n != name)

    if (
        "budget" in given
        and "delivery time" in given
        and "budget" not in cannot_be_met
        and not only_misses(best, "delivery time")  # else the best match already is this option
    ):
        slower = [c for c in pool if only_misses(c, "delivery time") and c.dish.id not in chosen]
        take("Within budget, slower delivery", min(slower, key=lambda c: (c.eta, rank(c)), default=None))
    within_budget = bool(picks)  # then "Keep your budget" would only repeat it

    for name in given:
        if best.misses[name] == 0:
            continue  # the best option already keeps it
        if name in cannot_be_met:
            if name in ("cuisine", "dish"):
                continue  # there is no "close" cuisine or dish
            closer = [c for c in pool if c.misses[name] < best.misses[name] and c.dish.id not in chosen]
            take(f"Closest to your {name}", min(closer, key=lambda c: (c.misses[name], rank(c)), default=None))
        elif not (name == "budget" and within_budget):
            keeps = (c for c in pool if c.misses[name] == 0 and c.dish.id not in chosen)
            take(f"Keep your {name}", min(keeps, key=rank, default=None))

    # Cheapest and fastest come from dishes that still match the food asked for, if any do.
    relevant = [c for c in pool if not c.misses.get("dish") and not c.misses.get("cuisine")] or pool
    lowest, soonest = min(c.dish.price for c in relevant), min(c.eta for c in relevant)
    shown = [best] + [c for _, c in picks]
    if not any(c.dish.price == lowest for c in shown):
        take("Cheapest option", min((c for c in relevant if c.dish.price == lowest), key=rank))
    shown = [best] + [c for _, c in picks]
    if not any(c.eta == soonest for c in shown):
        take("Fastest option", min((c for c in relevant if c.eta == soonest), key=rank))

    picks = picks[: limit - 1] + [("Best overall match", best)]
    # Say which option is cheapest and which is fastest, when it has no label of its own for it.
    for word, value, key in (("cheapest", lowest, lambda c: c.dish.price), ("fastest", soonest, lambda c: c.eta)):
        if not any(word in label.lower() for label, _ in picks):
            i = next((i for i, (_, c) in enumerate(picks) if key(c) == value), None)
            if i is not None:
                picks[i] = (f"{picks[i][0]} (also the {word})", picks[i][1])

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
