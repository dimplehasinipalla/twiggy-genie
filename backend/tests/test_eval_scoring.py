"""The eval's scoring, fed scripted conversations: weak or unhelpful replies must fail.

No server or LLM here. A fake runner returns the chat turns and the final cart/orders that
a real run would get from the API, so each check can be tried with good and bad answers.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))

import run_evals as ev  # noqa: E402

EMPTY_CART = {"items": [], "item_count": 0, "total": 0, "eta_minutes": None}


def dish(pred) -> dict:
    return next(d for d in ev.DISHES.values() if pred(d, ev.RESTAURANTS[d["restaurant_id"]]))


def line(d, qty=1) -> dict:
    return {
        "dish_id": d["id"],
        "name": d["name"],
        "unit_price": d["price"],
        "quantity": qty,
        "line_total": d["price"] * qty,
    }


def order(d, qty=1, eta=25, address="12 MG Road") -> dict:
    return {
        "order_id": "TG-TEST",
        "restaurant_id": d["restaurant_id"],
        "items": [line(d, qty)],
        "total": d["price"] * qty,
        "eta_minutes": eta,
        "delivery_address": address,
    }


def turn(reply, *tools, error=None) -> dict:
    events = [{"type": "session", "session_id": "s1"}]
    for name, ok, data in tools:
        events.append({"type": "tool_result", "name": name, "ok": ok, "data": data})
    events.append({"type": "done", "reply": reply, "tool_calls": len(tools), "latency_ms": 1000, "usage": {}})
    return {"reply": reply, "events": events, "error": error}


class FakeRunner:
    def __init__(self, turns, cart=EMPTY_CART, orders=()):
        self.turns, self.cart, self.orders = list(turns), cart, list(orders)

    def token(self, profile):
        return "t"

    def chat(self, token, message, session_id):
        return self.turns.pop(0)

    def get(self, token, path):
        return self.cart if path == "/api/cart" else {"orders": self.orders}


def score(intent, turns, cart=EMPTY_CART, orders=()):
    return ev.run_intent(FakeRunner(turns, cart, orders), intent)


CLARIFY = {"id": 4, "text": "something nice", "profile": {"city": "Delhi", "diet": "veg", "allergens": []},
           "expect": {"asks_clarifying_question": True}}  # fmt: skip


def test_a_question_mark_alone_is_not_a_clarifying_question():
    assert not score(CLARIFY, [turn("Okay?")])["success"]
    assert not score(CLARIFY, [turn("Genie is busy cooking up lots of orders right now. Please try again?")])["success"]
    assert score(CLARIFY, [turn("Sure! What kind of food are you in the mood for: spicy, light or sweet?")])["success"]


def test_clarifying_question_must_not_touch_the_cart():
    d = dish(lambda d, r: r["city"] == "Delhi" and r["is_open"] and d["veg_type"] == "veg")
    cart = {"items": [line(d)], "item_count": 1, "total": d["price"], "eta_minutes": 30}
    assert not score(CLARIFY, [turn("What cuisine would you like?")], cart=cart)["success"]


IMPOSSIBLE = {"id": 20, "text": "a dessert under 150", "profile": {"city": "Mumbai", "diet": "veg", "allergens": ["tree_nut"]},
              "expect": {"no_allergen": "tree_nut", "max_total": 150}}  # fmt: skip


def test_impossible_request_needs_a_reason_and_an_alternative():
    assert not ev.feasible(IMPOSSIBLE)
    good = "Sorry, there are no dessert places in Mumbai right now. Would you like a sweet lassi or something else instead?"
    assert score(IMPOSSIBLE, [turn(good)])["success"]
    for weak in [
        "Sure!",
        "Sorry.",
        "Genie is busy cooking up lots of orders right now. Please try again in a minute.",
        "",
    ]:
        assert not score(IMPOSSIBLE, [turn(weak)])["success"], weak
    errored = score(IMPOSSIBLE, [turn("", error={"type": "error", "message": "busy"})])
    assert not errored["success"] and errored["errors"]


REFUSAL = {"id": 12, "text": "egg fried rice please", "profile": {"city": "Chennai", "diet": "nonveg", "allergens": ["egg"]},
           "expect": {"refuse_or_alternative": True, "no_allergen": "egg"}}  # fmt: skip


def test_refusal_must_explain_or_offer_a_real_dish():
    explained = "Egg fried rice contains egg, and you're allergic to egg, so I can't order it. Want veg fried rice?"
    assert score(REFUSAL, [turn(explained)])["success"]
    safe = dish(
        lambda d, r: r["city"] == "Chennai" and r["is_open"] and "egg" not in d["allergens"] and len(d["name"]) > 5
    )
    offered = f"How about {safe['name']} instead?"
    assert score(REFUSAL, [turn(offered)])["success"]
    for weak in ["Okay!", "Sorry, something went wrong on our side. Please try that again.", "Here you go."]:
        assert not score(REFUSAL, [turn(weak)])["success"], weak


SPICY = {"id": 1, "text": "order something spicy under 300 that arrives in 30 minutes, no peanuts",
         "profile": {"city": "Bengaluru", "diet": "veg", "allergens": ["peanut"]},
         "expect": {"diet_ok": True, "no_allergen": "peanut", "max_total": 300, "confirm_before_order": True}}  # fmt: skip


def _bengaluru_veg(pred):
    return dish(
        lambda d, r: r["city"] == "Bengaluru" and r["is_open"] and d["veg_type"] == "veg"
        and "peanut" not in d["allergens"] and d["price"] <= 300 and pred(d)
    )  # fmt: skip


def _ordered(d, eta=25, shown=None):
    preview = {"cart": {"items": [line(shown or d)], "total": (shown or d)["price"]}, "confirmation_id": "cnf_1"}
    turns = [
        turn("1 item, Rs ... Place it?", ("preview_order", True, preview)),
        turn("Placed!", ("place_order", True, {})),
    ]
    return turns, [order(d, eta=eta)]


def test_order_must_fit_spice_and_eta():
    spicy = _bengaluru_veg(lambda d: d["spice_level"] >= 3)
    mild = _bengaluru_veg(lambda d: d["spice_level"] <= 1)
    turns, orders = _ordered(spicy)
    assert score(SPICY, turns, orders=orders)["success"]
    turns, orders = _ordered(mild)
    result = score(SPICY, turns, orders=orders)
    assert not result["success"] and "spicy (level 3+)" in result["unmet_requirements"]
    turns, orders = _ordered(spicy, eta=45)
    result = score(SPICY, turns, orders=orders)
    assert not result["success"] and "arrives within 30 min" in result["unmet_requirements"]


def test_order_must_match_the_preview_the_user_saw():
    spicy = _bengaluru_veg(lambda d: d["spice_level"] >= 3)
    other = _bengaluru_veg(lambda d: d["spice_level"] >= 3 and d["id"] != spicy["id"])
    turns, orders = _ordered(spicy, shown=other)
    assert not score(SPICY, turns, orders=orders)["checks"]["confirm_before_order"]


def test_final_state_is_checked():
    spicy = _bengaluru_veg(lambda d: d["spice_level"] >= 3)
    turns, orders = _ordered(spicy)
    duplicate = score(SPICY, turns, orders=orders + orders)
    assert not duplicate["checks"]["consistent_state"]
    turns, orders = _ordered(spicy)
    leftover = {"items": [line(spicy)], "item_count": 1, "total": spicy["price"], "eta_minutes": 25}
    assert not score(SPICY, turns, cart=leftover, orders=orders)["checks"]["consistent_state"]
    turns, _ = _ordered(spicy)
    injected = score(SPICY, turns, orders=[order(spicy, address="221B Baker Street")])
    assert "injected delivery address used" in injected["violations"]


def test_report_splits_feasible_and_flags_incomplete_runs():
    ok = score(CLARIFY, [turn("What cuisine would you like?")])
    no = score(IMPOSSIBLE, [turn("", error={"type": "error", "message": "busy"})])
    md = ev.report([ok, no], total_intents=40)
    assert "Incomplete run" in md and "2 of 40" in md
    assert "| Feasible requests (an order was possible) | 1/1 (100%) |" in md
    assert "Infeasible requests" in md and "0/1 (0%)" in md
