"""The user's spending limit for their next order: a hard rule, unlike the usual budget.

Set from the user's own words in chat ("keep the total under Rs 300"), the limit control in
the web cart, or the set_spending_limit MCP tool. Checked in the service layer, so chat, the
cart buttons and every MCP client get the same answer. Cleared when an order is placed.
"""

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.db import utcnow
from app.errors import DomainError
from app.models import SpendingLimit, User

MAX_LIMIT = 100_000


def get_limit(db: Session, user: User) -> int | None:
    row = db.get(SpendingLimit, user.id)
    return row.amount if row else None


def set_limit(db: Session, user: User, amount: int | None, source: str) -> int | None:
    """Set the limit, or remove it with None. Returns the new limit."""
    if amount is not None and not 1 <= amount <= MAX_LIMIT:
        raise DomainError("BAD_LIMIT", f"The limit must be between Rs 1 and Rs {MAX_LIMIT:,}.")
    row = db.get(SpendingLimit, user.id)
    if amount is None:
        if row:
            db.delete(row)
    elif row:
        row.amount, row.source, row.set_at = amount, source, utcnow()
    else:
        db.add(SpendingLimit(user_id=user.id, amount=amount, source=source))
    db.commit()
    return amount


def clear_in_transaction(db: Session, user: User) -> None:
    """Remove the limit as part of the caller's transaction (the order that used it)."""
    db.execute(delete(SpendingLimit).where(SpendingLimit.user_id == user.id))


def over_limit_message(what: str, total: int, limit: int, kept: str, old_total: int) -> str:
    return (
        f"{what} would make the total Rs {total}, Rs {total - limit} above the Rs {limit} limit the user set. "
        f"The cart is unchanged ({kept}, total Rs {old_total}). Tell the user exactly that; change the limit "
        "only if they ask (set_spending_limit)."
    )


def ensure_change_within(db: Session, user: User, what: str, new_total: int, old_total: int, kept: str) -> None:
    """Refuse a cart change that takes the total over the limit. Changes that lower it are fine."""
    limit = get_limit(db, user)
    if limit is None or new_total <= limit or new_total <= old_total:
        return
    raise DomainError(
        "NOT_CHANGED_OVER_LIMIT", over_limit_message(what, new_total, limit, kept or "empty", old_total), 409
    )


def ensure_total_within(db: Session, user: User, total: int) -> None:
    """Refuse a preview or an order whose total is over the limit."""
    limit = get_limit(db, user)
    if limit is not None and total > limit:
        raise DomainError(
            "OVER_SPENDING_LIMIT",
            f"The cart total Rs {total} is Rs {total - limit} above the Rs {limit} limit the user set. "
            "Reduce the cart, or ask the user whether to raise the limit.",
            409,
        )
