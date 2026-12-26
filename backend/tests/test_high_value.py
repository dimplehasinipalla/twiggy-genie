"""The Rs 2,000 rule and the confirmation checks, enforced by the server for any MCP client.

Boundary tests run on their own small database with test dishes at exact prices, so totals
of Rs 1,999 / 2,000 / 2,001 / 5,000 are easy to build. The MCP test at the end goes through
the real /mcp endpoint, the way an external AI assistant would.
"""

from datetime import timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from app.db import Base, make_engine, utcnow
from app.errors import DomainError
from app.models import Dish, Order, OrderConfirmation, Restaurant, User
from app.services.cart import add_to_cart
from app.services.orders import place_order, preview_order
from tests.conftest import eval_token
from tests.test_mcp import call

PRICES = {"X1999": 1999, "X2000": 2000, "X2001": 2001, "X2500": 2500, "X0100": 100}


@pytest.fixture
def shop(tmp_path):
    """A test restaurant in Bengaluru with dishes at exact prices, and a function to make users."""
    engine = make_engine(f"sqlite:///{tmp_path / 'shop.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with Session() as db:
        db.add(
            Restaurant(
                id="RTEST",
                name="Test Kitchen",
                city="Bengaluru",
                cuisine="North Indian",
                lat=12.97,
                lng=77.59,
                rating=4.5,
                open_hours="00:00-23:59",
                is_open=True,
                price_band=3,
            )
        )
        for dish_id, price in PRICES.items():
            db.add(
                Dish(
                    id=dish_id,
                    restaurant_id="RTEST",
                    name=f"Thali {price}",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=1,
                    allergens=[],
                    price=price,
                    prep_minutes=20,
                    rating=4.5,
                )
            )
        db.commit()

    made = []

    def new_user():
        with Session() as db:
            user = User(
                email=f"u{len(made)}@example.com",
                city="Bengaluru",
                lat=12.97,
                lng=77.59,
                diet="veg",
                allergens=[],
                default_budget=500,
            )
            db.add(user)
            db.commit()
            made.append(user.id)
            return user.id

    yield Session, new_user
    engine.dispose()


def _preview(Session, user_id, *dishes):
    with Session() as db:
        user = db.get(User, user_id)
        for dish_id, qty in dishes:
            add_to_cart(db, user, dish_id, qty)
        return preview_order(db, user)


def _place(Session, user_id, cid, confirm_high_value=False):
    """Place and return ("PLACED", order) or (error code, message)."""
    with Session() as db:
        try:
            order = place_order(db, db.get(User, user_id), cid, confirm_high_value)
            return "PLACED", order
        except DomainError as e:
            return e.code, e.message


def _orders(Session, user_id):
    with Session() as db:
        return db.query(Order).filter(Order.user_id == user_id).count()


# --- Boundaries -------------------------------------------------------------------------


@pytest.mark.parametrize("dish", ["X1999", "X2000"])
def test_up_to_2000_needs_one_confirmation(shop, dish):
    Session, new_user = shop
    uid = new_user()
    preview = _preview(Session, uid, (dish, 1))
    assert preview.cart.total == PRICES[dish] and not preview.requires_high_value_confirmation
    assert _place(Session, uid, preview.confirmation_id)[0] == "PLACED"
    assert _orders(Session, uid) == 1


@pytest.mark.parametrize("dishes,total", [((("X2001", 1),), 2001), ((("X2500", 2),), 5000)])
def test_above_2000_needs_two_stages(shop, dishes, total):
    Session, new_user = shop
    uid = new_user()
    preview = _preview(Session, uid, *dishes)
    assert preview.cart.total == total and preview.requires_high_value_confirmation
    cid = preview.confirmation_id

    # Stage one: even a client that sends confirm_high_value=true straight away is stopped,
    # and told the exact total to show the user.
    code, message = _place(Session, uid, cid, confirm_high_value=True)
    assert code == "HIGH_VALUE_NEEDS_CONFIRMATION" and f"Rs {total:,}" in message
    assert _orders(Session, uid) == 0

    # Stage two without the flag is still refused.
    assert _place(Session, uid, cid)[0] == "HIGH_VALUE_NEEDS_CONFIRMATION"
    assert _orders(Session, uid) == 0

    # Stage two with the flag places it, once.
    code, order = _place(Session, uid, cid, confirm_high_value=True)
    assert code == "PLACED" and order.total == total
    assert _place(Session, uid, cid, confirm_high_value=True)[0] == "CONFIRMATION_USED"
    assert _orders(Session, uid) == 1


def test_high_value_stage_one_does_not_carry_over_to_a_new_preview(shop):
    """Changing the cart after stage one means a new preview, which starts again at stage one."""
    Session, new_user = shop
    uid = new_user()
    first = _preview(Session, uid, ("X2500", 1))
    assert _place(Session, uid, first.confirmation_id)[0] == "HIGH_VALUE_NEEDS_CONFIRMATION"
    second = _preview(Session, uid, ("X0100", 1))  # cart is now Rs 2,600
    assert _place(Session, uid, second.confirmation_id, confirm_high_value=True)[0] == "HIGH_VALUE_NEEDS_CONFIRMATION"
    assert _orders(Session, uid) == 0


# --- Confirmation checks ------------------------------------------------------------------


def test_expired_confirmation(shop):
    Session, new_user = shop
    uid = new_user()
    cid = _preview(Session, uid, ("X0100", 1)).confirmation_id
    with Session() as db:
        db.get(OrderConfirmation, cid).expires_at = utcnow() - timedelta(seconds=1)
        db.commit()
    assert _place(Session, uid, cid)[0] == "CONFIRMATION_EXPIRED"
    assert _orders(Session, uid) == 0


def test_cart_changed_after_preview(shop):
    Session, new_user = shop
    uid = new_user()
    cid = _preview(Session, uid, ("X0100", 1)).confirmation_id
    with Session() as db:
        add_to_cart(db, db.get(User, uid), "X0100", 1)  # now 2 x, without a new preview
    assert _place(Session, uid, cid)[0] == "CART_CHANGED"
    assert _orders(Session, uid) == 0


def test_repeated_confirmation(shop):
    Session, new_user = shop
    uid = new_user()
    cid = _preview(Session, uid, ("X0100", 1)).confirmation_id
    assert _place(Session, uid, cid)[0] == "PLACED"
    assert _place(Session, uid, cid)[0] == "CONFIRMATION_USED"
    assert _orders(Session, uid) == 1


def test_confirmation_of_another_user(shop):
    Session, new_user = shop
    owner, other = new_user(), new_user()
    cid = _preview(Session, owner, ("X0100", 1)).confirmation_id
    _preview(Session, other, ("X0100", 1))  # the other user has the same cart
    code, message = _place(Session, other, cid)
    assert code == "CONFIRMATION_INVALID" and "Unknown confirmation id" in message  # doesn't reveal it exists
    assert _orders(Session, other) == 0 and _orders(Session, owner) == 0


# --- Over MCP, the way an external client calls it ------------------------------------------


def test_two_stages_over_mcp(client):
    token = eval_token(client, diet="nonveg")
    call(client, token, "add_to_cart", dish_id="D0001", quantity=10)  # Rs 3,430
    ok, preview = call(client, token, "preview_order")
    assert ok and preview["requires_high_value_confirmation"]
    cid = preview["confirmation_id"]

    ok, text = call(client, token, "place_order", confirmation_id=cid, confirm_high_value=True)
    assert not ok and "HIGH_VALUE_NEEDS_CONFIRMATION" in text and "Rs 3,430" in text
    ok, orders = call(client, token, "track_order")
    assert not ok  # nothing was placed

    ok, order = call(client, token, "place_order", confirmation_id=cid, confirm_high_value=True)
    assert ok and order["status"] == "PLACED" and order["total"] == 3430
    ok, text = call(client, token, "place_order", confirmation_id=cid, confirm_high_value=True)
    assert not ok and "CONFIRMATION_USED" in text


@pytest.mark.parametrize("field,value", [("address", "New address"), ("lat", 12.99), ("lng", 77.60)])
def test_destination_change_requires_new_consent(shop, field, value):
    Session, new_user = shop
    uid = new_user()
    preview = _preview(Session, uid, ("X0100", 1))
    with Session() as checkout:
        stale = checkout.get(User, uid)
        with Session() as settings:
            setattr(settings.get(User, uid), field, value)
            settings.commit()
        with pytest.raises(DomainError) as caught:
            place_order(checkout, stale, preview.confirmation_id)
        assert caught.value.code == "CART_CHANGED"
    assert _orders(Session, uid) == 0
    fresh = _preview(Session, uid)
    assert _place(Session, uid, fresh.confirmation_id)[0] == "PLACED"
    assert _orders(Session, uid) == 1
