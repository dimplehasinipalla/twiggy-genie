"""The user's spending limit is one rule for chat, the cart buttons and MCP.

Found in live review: after "keep the total under Rs 300" in chat, the cart's + button still took
the cart from Rs 184 to Rs 368 (with only a warning). The limit is now saved on the server and
checked in the service layer, so every client gets the same answer; only the user changes it.
"""

import pytest

from app.agent.policy import clears_limit, stated_limit
from tests.conftest import auth, eval_token
from tests.test_genie import FakeLLM, orders_of, results, turn
from tests.test_mcp import call


def _dish(client, token, low=151, high=299) -> dict:
    found = client.get("/api/restaurants", headers=auth(token), params={"max_price": high, "limit": 20}).json()
    return next(d for r in found["restaurants"] for d in r["matching_dishes"] if d["price"] >= low)


def _user_with_one_dish(client, limit=None):
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Chennai", budget=300)
    dish = _dish(client, token)
    client.post("/api/cart/items", headers=auth(token), json={"dish_id": dish["id"], "quantity": 1})
    if limit is not None:
        client.put("/api/cart/limit", headers=auth(token), json={"limit": limit})
    return token, dish


def _lines(client, token):
    return [(i["dish_id"], i["quantity"]) for i in client.get("/api/cart", headers=auth(token)).json()["items"]]


def _plus(client, token, dish, quantity):
    return client.patch(f"/api/cart/items/{dish['id']}", headers=auth(token), json={"quantity": quantity})


# --- The cart buttons (REST) ---------------------------------------------------------------


def test_plus_button_over_the_limit_leaves_the_cart_alone(client):
    token, dish = _user_with_one_dish(client, limit=300)
    r = _plus(client, token, dish, 2)
    assert r.status_code == 409 and r.json()["error"] == "NOT_CHANGED_OVER_LIMIT"
    assert f"total Rs {dish['price'] * 2}, Rs {dish['price'] * 2 - 300} above the Rs 300 limit" in r.json()["message"]
    assert _lines(client, token) == [(dish["id"], 1)]


def test_the_user_can_raise_or_remove_the_limit(client):
    token, dish = _user_with_one_dish(client, limit=300)
    cart = client.put("/api/cart/limit", headers=auth(token), json={"limit": dish["price"] * 2}).json()
    assert cart["spending_limit"] == dish["price"] * 2
    assert _plus(client, token, dish, 2).status_code == 200
    assert _plus(client, token, dish, 3).status_code == 409
    assert client.put("/api/cart/limit", headers=auth(token), json={"limit": None}).json()["spending_limit"] is None
    assert _plus(client, token, dish, 3).status_code == 200


def test_lowering_the_cart_is_always_allowed(client):
    token, dish = _user_with_one_dish(client)
    _plus(client, token, dish, 3)
    client.put("/api/cart/limit", headers=auth(token), json={"limit": 300})  # set after the cart grew
    cart = client.get("/api/cart", headers=auth(token)).json()
    assert any("limit you set" in w for w in cart["warnings"])
    assert _plus(client, token, dish, 2).status_code == 200  # going down is fine, even if still over
    assert _plus(client, token, dish, 3).status_code == 409  # going up is not


def test_no_limit_means_only_the_usual_budget_warning(client):
    token, dish = _user_with_one_dish(client)
    r = _plus(client, token, dish, 2)
    assert r.status_code == 200 and r.json()["over_budget"] and r.json()["spending_limit"] is None


def test_replacing_the_cart_over_the_limit_keeps_the_old_cart(client):
    token, dish = _user_with_one_dish(client, limit=200)
    here = client.get("/api/cart", headers=auth(token)).json()["restaurant_id"]
    other = next(
        d
        for r in client.get("/api/restaurants", headers=auth(token), params={"limit": 20}).json()["restaurants"]
        for d in r["matching_dishes"]
        if d["price"] > 200 and r["id"] != here
    )
    r = client.post(
        "/api/cart/items", headers=auth(token), json={"dish_id": other["id"], "quantity": 1, "replace_cart": True}
    )
    assert r.status_code == 409 and r.json()["error"] == "NOT_CHANGED_OVER_LIMIT"
    assert _lines(client, token) == [(dish["id"], 1)]  # the old cart was not emptied


# --- Preview and order ---------------------------------------------------------------------


def test_preview_and_order_respect_the_limit_and_the_order_clears_it(client):
    token, dish = _user_with_one_dish(client)
    _plus(client, token, dish, 2)
    client.put("/api/cart/limit", headers=auth(token), json={"limit": 300})
    ok, err = call(client, token, "preview_order")
    assert not ok and "OVER_SPENDING_LIMIT" in err

    _plus(client, token, dish, 1)
    ok, preview = call(client, token, "preview_order")
    assert ok
    client.put("/api/cart/limit", headers=auth(token), json={"limit": dish["price"] - 1})  # lowered after the preview
    ok, err = call(client, token, "place_order", confirmation_id=preview["confirmation_id"])
    assert not ok and "OVER_SPENDING_LIMIT" in err

    client.put("/api/cart/limit", headers=auth(token), json={"limit": 300})
    ok, preview = call(client, token, "preview_order")
    ok, order = call(client, token, "place_order", confirmation_id=preview["confirmation_id"])
    assert ok and client.get("/api/cart", headers=auth(token)).json()["spending_limit"] is None


# --- MCP ------------------------------------------------------------------------------------


def test_mcp_clients_get_the_same_rule(client):
    token, dish = _user_with_one_dish(client)
    ok, cart = call(client, token, "set_spending_limit", limit=300)
    assert ok and cart["spending_limit"] == 300
    ok, err = call(client, token, "update_cart_item", dish_id=dish["id"], quantity=2)
    assert not ok and "NOT_CHANGED_OVER_LIMIT" in err
    ok, err = call(client, token, "add_to_cart", dish_id=dish["id"], quantity=1)
    assert not ok and "NOT_CHANGED_OVER_LIMIT" in err
    assert call(client, token, "view_cart")[1]["items"][0]["quantity"] == 1
    ok, cart = call(client, token, "set_spending_limit", limit=None)
    assert ok and cart["spending_limit"] is None
    assert call(client, token, "update_cart_item", dish_id=dish["id"], quantity=2)[0]


# --- Chat -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "saved", "cleared"),
    [
        ("Yes, make it two, but keep the total under ₹300. Do not place the order.", 300, False),
        ("raise my limit to 400", 400, False),
        ("my budget is 600 for two", 600, False),
        ("Something spicy under Rs 300 in 30 minutes", None, False),  # a search, this turn only
        ("Show me two options under ₹150 each", None, False),  # a price per dish
        ("remove my limit", None, True),
        ("no limit please", None, True),
    ],
)
def test_which_messages_save_or_clear_a_limit(message, saved, cleared):
    assert stated_limit(message) == saved and clears_limit(message) is cleared


def test_a_limit_said_in_chat_holds_for_the_plus_button(client):
    token, dish = _user_with_one_dish(client)
    events = turn(token, "Yes, make it two, but keep the total under ₹300. Do not place the order.", FakeLLM(["OK."]))
    assert {"type": "limit", "limit": 300} in events
    assert _plus(client, token, dish, 2).status_code == 409  # the web page's + button, later
    turn(token, "raise my limit to 400", FakeLLM(["Done, your limit is Rs 400."]))
    assert client.get("/api/cart", headers=auth(token)).json()["spending_limit"] == 400
    turn(token, "remove my limit", FakeLLM(["Removed."]))
    assert client.get("/api/cart", headers=auth(token)).json()["spending_limit"] is None


def test_genie_cannot_raise_the_limit_on_its_own(client):
    token, dish = _user_with_one_dish(client, limit=300)
    llm = FakeLLM([[("set_spending_limit", {"limit": 400})], "Okay."])
    events = turn(token, "make it two please, it's fine", llm)
    blocked = results(events, "set_spending_limit")[0]
    assert not blocked["ok"] and "only the user" in blocked["data"]
    assert client.get("/api/cart", headers=auth(token)).json()["spending_limit"] == 300


def test_quick_make_it_two_explains_the_limit_without_the_model(client):
    token, dish = _user_with_one_dish(client, limit=300)
    events = turn(token, "make it two", FakeLLM([]))  # no model steps: answered in code
    reply = "".join(e["delta"] for e in events if e["type"] == "text")
    assert f"Rs {dish['price'] * 2 - 300} over the Rs 300 limit you set" in reply and "raise your limit" in reply
    assert _lines(client, token) == [(dish["id"], 1)] and orders_of(token) == 0


# --- What the customer sees -------------------------------------------------------------------


def test_customer_messages_carry_no_agent_instructions(client):
    """Live review: the web cart showed "Tell the user exactly that; change the limit only if
    they ask (set_spending_limit)". REST errors (what the page shows) are for the customer;
    the instructions for an AI agent go to MCP and Genie only."""
    token, dish = _user_with_one_dish(client, limit=300)
    message = _plus(client, token, dish, 2).json()["message"]
    assert message.endswith("Your cart is unchanged.")
    for internal in ("Tell the user", "set_spending_limit", "only if", "the user"):
        assert internal not in message
    ok, agent_text = call(client, token, "update_cart_item", dish_id=dish["id"], quantity=2)
    assert not ok and "set_spending_limit" in agent_text  # an AI client still gets the hint


def test_rest_error_messages_never_tell_an_agent_what_to_call(client):
    import re

    token = eval_token(client, diet="nonveg", city="Bengaluru")
    errors = [
        client.patch("/api/cart/items/D9999", headers=auth(token), json={"quantity": 2}),  # not in the cart
        client.post("/api/orders", headers=auth(token), json={"confirmation_id": "cnf_nope"}),  # unknown id
    ]
    for r in errors:
        assert r.status_code >= 400
        message = r.json()["message"]
        assert not re.search(r"\b(?:call|preview_order|add_to_cart|replace_cart|update_cart_item)\b", message), message


def test_web_files_are_rechecked_after_a_deploy(client):
    for path in ("/", "/app.js", "/style.css"):
        assert client.get(path).headers["cache-control"] == "no-cache"


def test_a_search_price_does_not_authorise_raising_a_saved_limit(client):
    token, _ = _user_with_one_dish(client, limit=300)
    llm = FakeLLM([[("set_spending_limit", {"limit": 400})], "OK."])
    events = turn(token, "Show options under Rs 400 each", llm)
    assert not results(events, "set_spending_limit")[0]["ok"]
    assert client.get("/api/cart", headers=auth(token)).json()["spending_limit"] == 300


def test_negative_limit_instructions_preserve_the_saved_amount(client):
    token, _ = _user_with_one_dish(client, limit=300)
    for message in ("Don't remove my limit", "Do not raise my limit to 400"):
        turn(token, message, FakeLLM(["OK."]))
        assert client.get("/api/cart", headers=auth(token)).json()["spending_limit"] == 300
