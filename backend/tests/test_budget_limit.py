"""A spending limit the user sets in a message is a hard rule for that turn.

Found in live testing: "Yes, make it two, but keep the total under Rs 300. Do not place the
order." The model explained that two would cost Rs 368, yet still changed the cart to two and
made a preview with an active "Yes, place it" button. Now the code refuses both, whatever the
model does, and the cart stays as it was.
"""

import pytest

from app.agent import shortcuts
from app.agent.policy import forbids_placing, spending_cap
from tests.conftest import auth, eval_token
from tests.test_genie import FakeLLM, orders_of, results, turn


@pytest.mark.parametrize(
    ("message", "cap"),
    [
        ("Yes, make it two, but keep the total under ₹300. Do not place the order.", 300),
        ("keep the total under Rs 300", 300),
        ("something below rs. 1,200 please", 1200),
        ("max 450", 450),
        ("budget of 600 for two people", 600),
        ("500 ke andar kuch bhi", 500),
        ("Something spicy under Rs 300 in 30 minutes", 300),
        ("anything under 30 minutes", None),  # a time limit, not money
        ("make it two", None),
        ("up to 2 plates", None),
    ],
)
def test_spending_cap_is_read_from_the_message(message, cap):
    assert spending_cap(message) == cap


@pytest.mark.parametrize(
    ("message", "forbids"),
    [
        ("Do not place the order.", True),
        ("don't order yet, just show me", True),
        ("abhi order mat karo", True),
        ("place the order", False),
        ("yes", False),
    ],
)
def test_do_not_place_is_recognised(message, forbids):
    assert forbids_placing(message) is forbids


def _cart_with_one_dish(client, token, low=151, high=299) -> dict:
    """Put one dish costing Rs low..high in the cart, so two of it are over Rs 300."""
    found = client.get("/api/restaurants", headers=auth(token), params={"max_price": high, "limit": 20}).json()
    dish = next(d for r in found["restaurants"] for d in r["matching_dishes"] if d["price"] >= low)
    cart = client.post("/api/cart/items", headers=auth(token), json={"dish_id": dish["id"], "quantity": 1}).json()
    assert cart["total"] == dish["price"]
    return dish


def test_make_it_two_over_the_limit_leaves_the_cart_alone(client):
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=300)
    dish = _cart_with_one_dish(client, token)
    llm = FakeLLM(
        [
            [("update_cart_item", {"dish_id": dish["id"], "quantity": 2})],
            [("preview_order", {})],
            "Two would cost more than Rs 300, so I kept your cart as it is.",
        ]
    )
    events = turn(token, "Yes, make it two, but keep the total under ₹300. Do not place the order.", llm)

    update = results(events, "update_cart_item")[0]
    assert not update["ok"] and "NOT_CHANGED_OVER_LIMIT" in update["data"]
    assert f"Rs {dish['price'] * 2}" in update["data"]
    assert f"Rs {dish['price'] * 2 - 300} above" in update["data"]
    assert not results(events, "preview_order")[0]["ok"]
    assert not any(e["type"] == "cart" for e in events)  # the UI is never told the cart changed

    cart = client.get("/api/cart", headers=auth(token)).json()
    assert [(i["dish_id"], i["quantity"]) for i in cart["items"]] == [(dish["id"], 1)]
    assert orders_of(token) == 0


def test_adding_over_the_limit_is_rolled_back(client):
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=300)
    dish = _cart_with_one_dish(client, token)
    llm = FakeLLM([[("add_to_cart", {"dish_id": dish["id"], "quantity": 1})], "That would be over Rs 300."])
    events = turn(token, "add one more, but keep it under 300", llm)

    add = results(events, "add_to_cart")[0]
    assert not add["ok"] and "NOT_CHANGED_OVER_LIMIT" in add["data"]
    cart = client.get("/api/cart", headers=auth(token)).json()
    assert [(i["dish_id"], i["quantity"]) for i in cart["items"]] == [(dish["id"], 1)]


def test_changes_within_the_limit_still_work(client):
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=300)
    dish = _cart_with_one_dish(client, token)
    llm = FakeLLM(
        [
            [("update_cart_item", {"dish_id": dish["id"], "quantity": 2})],
            [("preview_order", {})],
            "Updated. Shall I place this order?",
        ]
    )
    events = turn(token, f"make it two, keep it under Rs {dish['price'] * 2}", llm)
    assert results(events, "update_cart_item")[0]["ok"]
    assert results(events, "preview_order")[0]["ok"]


def test_do_not_place_means_no_preview(client):
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=1000)
    dish = _cart_with_one_dish(client, token)
    llm = FakeLLM(
        [
            [("update_cart_item", {"dish_id": dish["id"], "quantity": 2})],
            [("preview_order", {})],
            "Done, you have two in the cart.",
        ]
    )
    events = turn(token, "make it two but don't place the order", llm)
    assert results(events, "update_cart_item")[0]["ok"]  # the change itself was allowed
    preview = results(events, "preview_order")[0]
    assert not preview["ok"] and "not to place" in preview["data"]


def test_quick_quantity_change_warns_when_over_the_usual_budget(client):
    """Plain "make it two" (no limit in the message) still changes it, but says it's over budget."""
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=300)
    dish = _cart_with_one_dish(client, token)
    events = turn(token, "make it two", FakeLLM([]))
    reply = "".join(e["delta"] for e in events if e["type"] == "text")
    assert f"Rs {dish['price'] * 2 - 300} above your usual budget of Rs 300" in reply
    assert shortcuts.asked_to_place(reply)  # a plain yes after the warning is informed consent


def test_no_preview_of_the_old_cart_after_a_refused_change(client):
    """Without "do not place": the refused change must not turn into a preview of the old cart."""
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=300)
    dish = _cart_with_one_dish(client, token)
    llm = FakeLLM(
        [
            [("update_cart_item", {"dish_id": dish["id"], "quantity": 2})],
            [("preview_order", {})],
            "Two would be over Rs 300.",
        ]
    )
    events = turn(token, "make it two, keep it under 300", llm)
    assert not results(events, "update_cart_item")[0]["ok"]
    preview = results(events, "preview_order")[0]
    assert not preview["ok"] and "refused" in preview["data"]
