"""G2: preference memory. "Your usual from Meghana's?"

A user's "usual" is computed from their past orders, never stored separately, so it
can't drift out of sync with what they actually ordered. Cancelled orders don't count.
Each dish is re-checked against the current profile: if the user has since added an
allergy, an old favourite that now breaks it is marked not allowed.
"""

from collections import Counter, defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.commerce_schemas import UsualDish, UsualOrders, UsualRestaurant
from app.guardrails import dish_violations
from app.models import Dish, Order, Restaurant, User

MAX_RESTAURANTS = 3
MAX_DISHES = 5


def usual_orders(db: Session, user: User) -> UsualOrders:
    orders = db.scalars(
        select(Order)
        .where(Order.user_id == user.id, Order.status != "CANCELLED")
        .options(selectinload(Order.items))
        .order_by(Order.placed_at.desc())
    ).all()

    per_restaurant: dict[str, list[Order]] = defaultdict(list)
    for o in orders:
        per_restaurant[o.restaurant_id].append(o)

    usuals: list[UsualRestaurant] = []
    for restaurant_id, rest_orders in per_restaurant.items():
        restaurant = db.get(Restaurant, restaurant_id)
        times: Counter[str] = Counter()
        quantities: dict[str, Counter[int]] = defaultdict(Counter)
        for o in rest_orders:
            for item in o.items:
                times[item.dish_id] += 1
                quantities[item.dish_id][item.quantity] += 1

        dishes = []
        for dish_id, count in times.most_common(MAX_DISHES):
            dish = db.get(Dish, dish_id)
            dishes.append(
                UsualDish(
                    dish_id=dish_id,
                    name=dish.name,
                    price=dish.price,
                    times_ordered=count,
                    usual_quantity=quantities[dish_id].most_common(1)[0][0],
                    allowed=not dish_violations(user, dish),
                )
            )
        usuals.append(
            UsualRestaurant(
                restaurant_id=restaurant_id,
                restaurant_name=restaurant.name,
                is_open=restaurant.is_open,
                times_ordered=len(rest_orders),
                last_ordered_at=rest_orders[0].placed_at,
                dishes=dishes,
            )
        )

    usuals.sort(key=lambda u: (-u.times_ordered, -u.last_ordered_at.timestamp()))
    usuals = usuals[:MAX_RESTAURANTS]
    note = (
        "Based on past orders. Re-add dishes by id with add_to_cart; dishes with allowed=false now break "
        "the user's diet or allergens."
        if usuals
        else "No past orders yet."
    )
    return UsualOrders(usuals=usuals, note=note)


def usual_summary(db: Session, user: User) -> str:
    """One line per favourite restaurant, for Genie's system prompt."""
    usual = usual_orders(db, user)
    if not usual.usuals:
        return "none yet"
    lines = []
    for u in usual.usuals:
        dishes = ", ".join(f"{d.usual_quantity} x {d.name} ({d.dish_id}, Rs {d.price})" for d in u.dishes if d.allowed)
        status = "" if u.is_open else " [closed now]"
        lines.append(f"{u.restaurant_name} ({u.restaurant_id}){status}, ordered {u.times_ordered}x: {dishes}")
    return "; ".join(lines)
