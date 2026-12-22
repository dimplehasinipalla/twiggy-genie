"""REST API over the commerce services. Every route acts as the logged-in user."""

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.commerce_schemas import (
    CartView,
    MenuResult,
    OrderList,
    OrderOut,
    PreviewResult,
    SearchResult,
    UsualOrders,
)
from app.db import SessionLocal
from app.deps import CurrentUser, DbSession
from app.guardrails import MAX_QTY_PER_ITEM
from app.models import User
from app.services import cart, catalog, limits, orders, preferences
from app.services.suggestions import meal_slot, suggestions_for

router = APIRouter(prefix="/api", tags=["commerce"])


class Suggestions(BaseModel):
    meal: str = Field(description="breakfast, lunch, evening snack, dinner or late-night bite (IST)")
    suggestions: list[str]


@router.get("/suggestions", response_model=Suggestions)
def suggestions(user: CurrentUser, db: DbSession) -> Suggestions:
    """Quick-start prompts for this user: their city, diet and allergens, usual orders and the time of day."""
    return Suggestions(meal=meal_slot()[0], suggestions=suggestions_for(db, user))


@router.get("/restaurants", response_model=SearchResult)
def search(
    user: CurrentUser,
    db: DbSession,
    query: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = Query(None, ge=0),
    min_rating: float | None = Query(None, ge=0, le=5),
    max_eta_minutes: int | None = Query(None, ge=1),
    min_spice: int | None = Query(None, ge=0, le=5),
    max_spice: int | None = Query(None, ge=0, le=5),
    include_closed: bool = False,
    limit: int = Query(10, ge=1, le=20),
) -> SearchResult:
    return catalog.search_restaurants(
        db,
        user,
        query=query,
        cuisine=cuisine,
        veg_only=veg_only,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
        min_spice=min_spice,
        max_spice=max_spice,
        include_closed=include_closed,
        limit=limit,
    )


@router.get("/restaurants/{restaurant_id}/menu", response_model=MenuResult)
def menu(restaurant_id: str, user: CurrentUser, db: DbSession) -> MenuResult:
    return catalog.get_menu(db, user, restaurant_id)


class AddItem(BaseModel):
    dish_id: str
    quantity: int = Field(1, ge=1, le=MAX_QTY_PER_ITEM)
    replace_cart: bool = False


class SetQuantity(BaseModel):
    quantity: int = Field(ge=0, le=MAX_QTY_PER_ITEM)


@router.get("/cart", response_model=CartView)
def view_cart(user: CurrentUser, db: DbSession) -> CartView:
    return cart.cart_view(db, user)


@router.post("/cart/items", response_model=CartView)
def add_item(body: AddItem, user: CurrentUser, db: DbSession) -> CartView:
    return cart.add_to_cart(db, user, body.dish_id, body.quantity, body.replace_cart)


@router.patch("/cart/items/{dish_id}", response_model=CartView)
def set_quantity(dish_id: str, body: SetQuantity, user: CurrentUser, db: DbSession) -> CartView:
    return cart.update_cart_item(db, user, dish_id, body.quantity)


class SetLimit(BaseModel):
    limit: int | None = Field(default=None, ge=1, le=100_000, description="Rupees; null removes the limit")


@router.put("/cart/limit", response_model=CartView)
def set_limit(body: SetLimit, user: CurrentUser, db: DbSession) -> CartView:
    """The user's own spending limit for this order (the web cart's limit control)."""
    limits.set_limit(db, user, body.limit, "web")
    return cart.cart_view(db, user)


@router.delete("/cart", response_model=CartView)
def empty_cart(user: CurrentUser, db: DbSession) -> CartView:
    return cart.clear_cart(db, user)


class PlaceOrder(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


@router.post("/orders/preview", response_model=PreviewResult)
def preview(user: CurrentUser, db: DbSession) -> PreviewResult:
    return orders.preview_order(db, user)


@router.post("/orders", response_model=OrderOut, status_code=201)
def place(body: PlaceOrder, user: CurrentUser, db: DbSession) -> OrderOut:
    return orders.place_order(db, user, body.confirmation_id, body.confirm_high_value)


@router.get("/orders", response_model=OrderList)
def my_orders(user: CurrentUser, db: DbSession) -> OrderList:
    return orders.list_orders(db, user)


@router.get("/orders/usual", response_model=UsualOrders)
def usual(user: CurrentUser, db: DbSession) -> UsualOrders:
    return preferences.usual_orders(db, user)


@router.get("/orders/{order_id}", response_model=OrderOut)
def get_order(order_id: str, user: CurrentUser, db: DbSession) -> OrderOut:
    return orders.track_order(db, user, order_id)


@router.post("/orders/{order_id}/cancel", response_model=OrderOut)
def cancel(order_id: str, user: CurrentUser, db: DbSession) -> OrderOut:
    return orders.cancel_order(db, user, order_id)


@router.get("/orders/{order_id}/events")
async def order_events(order_id: str, user: CurrentUser) -> StreamingResponse:
    """Server-Sent Events: pushes the order every time its status changes, until it ends (G3)."""
    with SessionLocal() as db:
        orders.track_order(db, user, order_id)  # 404 now, before streaming, if not this user's order
    user_id = user.id

    async def stream() -> AsyncIterator[str]:
        last = None
        while True:
            with SessionLocal() as db:
                owner = db.get(User, user_id)
                snapshot = orders.track_order(db, owner, order_id)
            if snapshot.status != last:
                last = snapshot.status
                yield f"event: status\ndata: {json.dumps(snapshot.model_dump(mode='json'))}\n\n"
            if snapshot.status in ("DELIVERED", "CANCELLED"):
                break
            await asyncio.sleep(1)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
