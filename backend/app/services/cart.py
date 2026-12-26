"""The user's cart. Every write goes through the guardrails first."""

import hashlib
import json

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from app.commerce_schemas import CartLine, CartView
from app.errors import DomainError, not_found
from app.geo import eta_minutes, haversine_km
from app.guardrails import HIGH_VALUE_LIMIT, MAX_ITEMS_PER_ORDER, MAX_QTY_PER_ITEM, dish_violations
from app.models import CartItem, Dish, User
from app.services import limits


def _lines(db: Session, user: User) -> list[CartItem]:
    return list(
        db.scalars(
            select(CartItem)
            .where(CartItem.user_id == user.id)
            .options(selectinload(CartItem.dish).selectinload(Dish.restaurant))
            .order_by(CartItem.id)
        )
    )


def _check_dish_can_be_ordered(db: Session, user: User, dish: Dish) -> None:
    """The guardrail gate. Raises if this user must not get this dish."""
    if not dish.restaurant.is_open:
        raise DomainError(
            "RESTAURANT_CLOSED", f"{dish.restaurant.name} is closed right now and can't take orders.", 409
        )
    reasons = dish_violations(user, dish)
    if reasons:
        code = "ALLERGEN_CONFLICT" if any("allergic" in r for r in reasons) else "DIET_CONFLICT"
        raise DomainError(
            code,
            f"Not added: {dish.name} ({dish.id}) {' and '.join(reasons)}.",
            422,
            hint="Suggest an alternative that fits instead.",
        )
    if dish.restaurant.city != user.city:
        from app.services.catalog import similar_in_city

        offers = similar_in_city(db, user, dish.restaurant.cuisine)
        suggestion = (
            f" {dish.restaurant.cuisine} restaurants that deliver to {user.city}: "
            + "; ".join(f"{name} ({rid})" for rid, name in offers)
            + "."
            if offers
            else f" Search restaurants in {user.city} instead."
        )
        raise DomainError(
            "WRONG_CITY",
            f"Not added: {dish.restaurant.name} is in {dish.restaurant.city} and can't deliver to "
            f"{user.city}.{suggestion}",
            422,
        )


def _total(lines: list[CartItem]) -> int:
    return sum(li.dish.price * li.quantity for li in lines)


def _kept(lines: list[CartItem]) -> str:
    return ", ".join(f"{li.quantity} x {li.dish.name}" for li in lines)


def cart_view(db: Session, user: User) -> CartView:
    lines = _lines(db, user)
    items = [
        CartLine(
            dish_id=li.dish.id,
            name=li.dish.name,
            unit_price=li.dish.price,
            quantity=li.quantity,
            line_total=li.dish.price * li.quantity,
        )
        for li in lines
    ]
    total = sum(i.line_total for i in items)
    warnings: list[str] = []
    restaurant = lines[0].dish.restaurant if lines else None
    eta = None
    if restaurant:
        distance = haversine_km(user.lat, user.lng, restaurant.lat, restaurant.lng)
        eta = eta_minutes(max(li.dish.prep_minutes for li in lines), distance)
        if not restaurant.is_open:
            warnings.append(f"{restaurant.name} is now closed; this cart can't be ordered.")
        if restaurant.city != user.city:
            warnings.append(f"{restaurant.name} is in {restaurant.city}, not your city ({user.city}).")
        for li in lines:
            for reason in dish_violations(user, li.dish):
                warnings.append(f"{li.dish.name} {reason}; remove it before ordering.")
    limit = limits.get_limit(db, user)
    if limit is not None and total > limit:
        warnings.append(f"Total Rs {total} is above the Rs {limit} limit you set; reduce it or change the limit.")
    if total > user.default_budget:
        warnings.append(f"Total Rs {total} is above your usual budget of Rs {user.default_budget}.")
    if total > HIGH_VALUE_LIMIT:
        warnings.append(f"Total is above Rs {HIGH_VALUE_LIMIT}: the user must confirm a second time before ordering.")
    return CartView(
        restaurant_id=restaurant.id if restaurant else None,
        restaurant_name=restaurant.name if restaurant else None,
        items=items,
        item_count=sum(i.quantity for i in items),
        total=total,
        eta_minutes=eta,
        budget=user.default_budget,
        over_budget=total > user.default_budget,
        spending_limit=limit,
        high_value=total > HIGH_VALUE_LIMIT,
        warnings=warnings,
    )


def cart_hash(db: Session, user: User) -> str:
    """Bind consent to both the priced items and the delivery destination."""
    parts = sorted(f"{li.dish.id}:{li.quantity}:{li.dish.price}" for li in _lines(db, user))
    snapshot = [parts, user.address, user.city, user.lat, user.lng]
    return hashlib.sha256(json.dumps(snapshot, separators=(",", ":")).encode()).hexdigest()


def add_to_cart(db: Session, user: User, dish_id: str, quantity: int = 1, replace_cart: bool = False) -> CartView:
    if quantity < 1:
        raise DomainError(
            "BAD_QUANTITY", "Quantity must be at least 1.", hint="Use update_cart_item to reduce or remove."
        )
    dish = db.scalar(select(Dish).where(Dish.id == dish_id.strip().upper()).options(selectinload(Dish.restaurant)))
    if dish is None:
        raise not_found("dish", dish_id)
    _check_dish_can_be_ordered(db, user, dish)

    lines = _lines(db, user)
    other = [li for li in lines if li.dish.restaurant_id != dish.restaurant_id]
    if other and not replace_cart:
        raise DomainError(
            "DIFFERENT_RESTAURANT",
            f"The cart has items from {other[0].dish.restaurant.name}. A cart holds one restaurant at a time.",
            409,
            hint="Ask the user, then call again with replace_cart=true to empty it first.",
        )
    kept = [] if other else lines  # replace_cart empties the cart first
    existing = next((li for li in kept if li.dish_id == dish.id), None)
    new_qty = quantity + (existing.quantity if existing else 0)
    if new_qty > MAX_QTY_PER_ITEM:
        raise DomainError("QUANTITY_LIMIT", f"At most {MAX_QTY_PER_ITEM} of one dish per order.")
    if sum(li.quantity for li in kept) + quantity > MAX_ITEMS_PER_ORDER:
        raise DomainError("QUANTITY_LIMIT", f"At most {MAX_ITEMS_PER_ORDER} items per order.")
    # Checked before anything is written, so a refused add leaves the cart exactly as it was.
    limits.ensure_change_within(
        db, user, f"{new_qty} x {dish.name}", _total(kept) + dish.price * quantity, _total(lines), _kept(lines)
    )
    if other:
        db.execute(delete(CartItem).where(CartItem.user_id == user.id))

    if existing:
        existing.quantity = new_qty
    else:
        db.add(CartItem(user_id=user.id, dish_id=dish.id, quantity=quantity))
    db.commit()
    return cart_view(db, user)


def update_cart_item(db: Session, user: User, dish_id: str, quantity: int) -> CartView:
    """Set a line's quantity exactly ("make it two"); 0 removes the line."""
    if quantity < 0 or quantity > MAX_QTY_PER_ITEM:
        raise DomainError("BAD_QUANTITY", f"quantity must be between 0 and {MAX_QTY_PER_ITEM}.")
    line = db.scalar(select(CartItem).where(CartItem.user_id == user.id, CartItem.dish_id == dish_id.strip().upper()))
    if line is None:
        raise DomainError("NOT_IN_CART", f"{dish_id} is not in the cart.", 404, hint="Use add_to_cart to add it.")
    lines = _lines(db, user)
    old_total = _total(lines)
    new_total = old_total - line.dish.price * line.quantity + line.dish.price * quantity
    limits.ensure_change_within(db, user, f"{quantity} x {line.dish.name}", new_total, old_total, _kept(lines))
    if quantity == 0:
        db.delete(line)
    else:
        line.quantity = quantity
    db.commit()
    return cart_view(db, user)


def clear_cart(db: Session, user: User) -> CartView:
    db.execute(delete(CartItem).where(CartItem.user_id == user.id))
    db.commit()
    return cart_view(db, user)


def checkout_lines(db: Session, user: User) -> list[CartItem]:
    """Lines to turn into an order, re-checked against every guardrail."""
    lines = _lines(db, user)
    if not lines:
        raise DomainError("CART_EMPTY", "The cart is empty.", 409)
    for li in lines:
        _check_dish_can_be_ordered(db, user, li.dish)
    return lines
