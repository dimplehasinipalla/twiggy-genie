"""Constraint relaxation: when nothing matches, offer real alternatives that relax only soft
preferences (budget, time, spice, cuisine, dish, rating), never allergens, diet, closed
restaurants or the delivery city, and only add one after the user chooses."""

import itertools

from app.agent.genie import _slim
from app.db import SessionLocal
from app.guardrails import dish_violations
from app.models import Dish, Restaurant
from app.security import user_from_token
from app.services import relax
from tests.conftest import auth, eval_token
from tests.test_genie import FakeLLM, results, turn

SPICY_VEG_CHEAP_FAST = {"max_price": 150, "max_eta_minutes": 20, "min_spice": 3}


def search(client, token, **params) -> dict:
    return client.get("/api/restaurants", headers=auth(token), params=params).json()


def test_the_review_example_gets_real_alternatives(client):
    """'Spicy vegetarian food under Rs 150 within 20 minutes without peanuts' in Bengaluru."""
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    found = search(client, token, **SPICY_VEG_CHEAP_FAST)
    assert found["count"] == 0 and found["alternatives"]
    assert found["never_relaxed"] == ["allergens", "diet", "closed restaurants", "delivery city"]
    assert "delivery time" in found["cannot_be_met"]  # nothing safe arrives within 20 min there
    options = found["alternatives"]
    assert [o["option"] for o in options] == list(range(1, len(options) + 1))
    assert options[-1]["label"].startswith("Best overall match")
    assert len({o["dish_id"] for o in options}) == len(options)  # distinct choices

    with SessionLocal() as db:
        user = user_from_token(db, token)
        for o in options:
            dish = db.get(Dish, o["dish_id"])
            # Real catalogue numbers, and every hard rule still holds.
            assert (dish.name, dish.price, dish.spice_level) == (o["dish_name"], o["price"], o["spice_level"])
            assert dish.restaurant.city == "Bengaluru" and dish.restaurant.is_open
            assert not dish_violations(user, dish) and dish.veg_type == "veg"
            assert "peanut" not in (dish.allergens or [])
            assert o["relaxed"], "an option that relaxes nothing would have been a match"
            for r in o["relaxed"]:
                assert r["preference"] in ("budget", "delivery time", "spice level")


def test_labels_are_honest(client):
    """'Keep your X' keeps X, and appears only when the best overall option gives X up."""
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Hyderabad")
    # (Budgets some dish can meet: when none can, Genie asks before showing pricier dishes.)
    for params in [
        {"query": "paneer tikka", "max_price": 250, "max_eta_minutes": 25},
        {"query": "paneer tikka", "max_price": 200, "max_eta_minutes": 20},
    ]:
        options = search(client, token, **params)["alternatives"]
        assert options
        best = options[-1]
        for o in options[:-1]:
            name = o["label"].removeprefix("Keep your ").removeprefix("Closest to your ")
            assert name not in best["kept"], (o["label"], best)
            if o["label"].startswith("Keep your"):
                assert name in o["kept"]


def test_hard_rules_are_never_relaxed_whatever_the_filters(client):
    """Across many filter combinations, every alternative is safe, open and in the user's city."""
    profiles = [("veg", ["peanut"], "Chennai"), ("jain", ["dairy"], "Mumbai"), ("nonveg", ["shellfish"], "Pune")]
    filters = [
        {"max_price": 60},
        {"max_eta_minutes": 15, "min_spice": 5},
        {"cuisine": "Seafood", "max_price": 100},
        {"query": "prawn", "max_eta_minutes": 25},
        {"cuisine": "Desserts", "min_rating": 4.9},
    ]
    with SessionLocal() as db:
        for (diet, allergens, city), params in itertools.product(profiles, filters):
            token = eval_token(client, diet=diet, allergens=allergens, city=city)
            user = user_from_token(db, token)
            found = search(client, token, **params)
            for o in found["alternatives"]:
                dish = db.get(Dish, o["dish_id"])
                assert not dish_violations(user, dish), (diet, allergens, params, o)
                assert dish.restaurant.city == city and dish.restaurant.is_open, o


def test_no_alternatives_when_only_hard_rules_were_given():
    soft = relax.Soft([], None, None, None, None, None, None, None)
    with SessionLocal() as db:
        restaurants = db.query(Restaurant).all()
        assert relax.alternatives(restaurants, None, soft, False, lambda *a: True) == ([], [])


def test_exact_matches_have_no_alternatives(client):
    token = eval_token(client, diet="nonveg", city="Bengaluru")
    found = search(client, token, query="dosa")
    assert found["count"] > 0 and found["alternatives"] == [] and found["never_relaxed"] == []


def test_the_model_sees_the_options_compactly(client):
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    slim = _slim("search_restaurants", search(client, token, **SPICY_VEG_CHEAP_FAST))
    assert slim["count"] == 0 and slim["cannot_be_met"] == ["delivery time"]
    assert all("instead of" in change for o in slim["alternatives"] for change in o["changes"])


def test_genie_cannot_add_a_relaxed_dish_before_the_user_chooses(client):
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru")
    options = search(client, token, **SPICY_VEG_CHEAP_FAST)["alternatives"]
    llm = FakeLLM(
        [
            [("search_restaurants", SPICY_VEG_CHEAP_FAST)],
            [("add_to_cart", {"dish_id": options[0]["dish_id"]})],  # the model picks for the user
            [("search_restaurants", {"min_spice": 3})],  # or widens the search itself
            [("add_to_cart", {"dish_id": "D0001"})],
            "I couldn't find an exact match. Option 1: ... Which would you prefer?",
            [("add_to_cart", {"dish_id": options[0]["dish_id"]}), ("preview_order", {})],
            "Here's your order. Shall I place it?",
        ]
    )
    first = turn(token, "spicy veg under 150 in 20 minutes", llm)
    adds = results(first, "add_to_cart")
    assert len(adds) == 2 and not any(a["ok"] for a in adds)
    assert all("BLOCKED_BY_GENIE" in a["data"] for a in adds)

    second = turn(token, f"Option 1: {options[0]['dish_name']}", llm, first[0]["session_id"])
    assert results(second, "add_to_cart")[0]["ok"]  # the user chose: now it may be added
    assert results(second, "preview_order")[0]["ok"]


def test_diet_and_meal_words_do_not_narrow_the_search(client):
    """Eval #2, 'get me a light jain lunch' (Mumbai): no dish is *named* jain, so the word must not
    turn a normal request into 'no exact match'. The Jain rule itself comes from the profile."""
    token = eval_token(client, diet="jain", allergens=[], city="Mumbai")
    found = search(client, token, query="light jain lunch")
    assert found["count"] > 0 and not found["alternatives"]
    with SessionLocal() as db:
        user = user_from_token(db, token)
        for r in found["restaurants"]:
            for d in r["matching_dishes"]:
                assert not dish_violations(user, db.get(Dish, d["id"]))  # still Jain-safe


def test_words_that_are_in_names_still_narrow_the_search(client):
    """'veg' is part of real dish names (Veg Biryani), so it keeps narrowing; a real dish that
    doesn't exist in the city still finds nothing."""
    token = eval_token(client, diet="nonveg", allergens=[], city="Hyderabad")
    found = search(client, token, query="veg biryani")
    names = [d["name"].lower() for r in found["restaurants"] for d in r["matching_dishes"]]
    assert names and all("veg" in n and "biryani" in n for n in names)
    # A real dish word that no menu has still finds nothing; only the meal word is ignored.
    assert search(client, token, query="sushi lunch")["count"] == 0


JAIN_LUNCH_CALL = {"max_spice": 1, "query": "jain", "cuisine": "North Indian", "veg_only": True}


def test_genie_drops_a_cuisine_the_user_never_asked_for(client):
    """Eval #2 on the live site: the model added cuisine 'North Indian' to 'a light jain lunch',
    which matched nothing in Mumbai and turned a normal request into 'which would you prefer?'."""
    token = eval_token(client, diet="jain", allergens=[], city="Mumbai")
    llm = FakeLLM([[("search_restaurants", JAIN_LUNCH_CALL)], "Here are light Jain lunches."])
    events = turn(token, "get me a light jain lunch", llm)
    found = results(events, "search_restaurants")[0]["data"]
    assert found["count"] > 0 and not found.get("alternatives")
    assert "without cuisine 'North Indian'" in found["note"]
    call = next(e for e in events if e["type"] == "tool_call")
    assert "cuisine" not in call["arguments"]  # the trace shows the search that really ran
    with SessionLocal() as db:
        user = user_from_token(db, token)
        for r in found["restaurants"]:
            for d in r["matching_dishes"]:
                assert not dish_violations(user, db.get(Dish, d["id"]))  # still Jain-safe
                assert d["spice_level"] <= 1  # the user's own "light" still applies


def test_genie_keeps_a_cuisine_the_user_asked_for(client):
    """If the user named the cuisine, an empty search stays empty and they choose an alternative."""
    token = eval_token(client, diet="jain", allergens=[], city="Mumbai")
    llm = FakeLLM([[("search_restaurants", JAIN_LUNCH_CALL)], "Which would you prefer?"])
    events = turn(token, "a light north indian jain lunch", llm)
    found = results(events, "search_restaurants")[0]["data"]
    assert found["count"] == 0 and found["alternatives"]


def test_nothing_at_that_price_asks_before_showing_pricier_dishes(client):
    """Live review: "two cheaper vegetarian options under Rs 150" in Chennai, where no dish that
    fits costs that little. Genie offered Rs 272 and Rs 184 dishes, none cheaper than the Rs 184
    already in the cart. Now it names the lowest price and asks before showing pricier dishes."""
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Chennai", budget=300)
    found = search(client, token, max_price=150)
    assert found["count"] == 0 and found["cannot_be_met"] == ["budget"]
    assert found["alternatives"] == []  # nothing pricier is shown unasked

    with SessionLocal() as db:
        user = user_from_token(db, token)
        safe = [
            d
            for r in db.query(Restaurant).filter_by(city="Chennai", is_open=True)
            for d in r.dishes
            if not dish_violations(user, d) and d.veg_type == "veg"
        ]
    lowest = min(d.price for d in safe)
    assert f"costs Rs 150 or less; the lowest price is Rs {lowest}" in found["ask"]
    assert found["ask"].endswith("Would you like to see options above Rs 150?")


def test_missing_food_is_named_before_the_price(client):
    """Eval run 6, #34: "a dessert under 150" in Hyderabad. The reply named the cheapest dish in the
    city (an Idli Sambar) and never said that Hyderabad has no desserts, at any price."""
    token = eval_token(client, diet="veg", allergens=["tree_nut"], city="Hyderabad")
    assert search(client, token, cuisine="Desserts")["count"] == 0  # none at any price
    for params in ({"cuisine": "Desserts"}, {"query": "dessert"}, {"query": "dessert", "cuisine": "Desserts"}):
        found = search(client, token, max_price=150, **params)
        assert found["ask"].startswith("There's no dessert in Hyderabad"), (params, found["ask"])
        assert found["ask"].endswith("Would you like to see other dishes above Rs 150?")
        assert found["alternatives"] == []

    # The food exists but costs more: the price is the only thing missing.
    chennai = eval_token(client, diet="veg", allergens=["peanut"], city="Chennai")
    assert search(client, chennai, query="chilli paneer")["count"] > 0
    assert search(client, chennai, query="chilli paneer", max_price=150)["ask"].startswith("Nothing in Chennai")


def test_genie_cannot_add_a_pricier_dish_before_the_user_agrees(client):
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Chennai", budget=300)
    cheapest = min(
        (d for r in search(client, token, max_price=400, limit=20)["restaurants"] for d in r["matching_dishes"]),
        key=lambda d: d["price"],
    )
    llm = FakeLLM(
        [
            [("search_restaurants", {"max_price": 150}), ("add_to_cart", {"dish_id": cheapest["id"]})],
            "Nothing costs that little here.",
        ]
    )
    events = turn(token, "something under 150", llm)
    add = results(events, "add_to_cart")[0]
    assert not add["ok"] and "BLOCKED_BY_GENIE" in add["data"]


def test_within_budget_option_relaxes_only_the_delivery_time(client):
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Chennai", budget=300)
    # The best overall match there is a Rs 272 biryani (over budget); a Rs 184 dish keeps the budget.
    found = search(client, token, max_price=250, max_eta_minutes=20, min_spice=3)
    slower = next(o for o in found["alternatives"] if o["label"].startswith("Within budget, slower delivery"))
    assert slower["price"] <= 250 and slower["spice_level"] >= 3
    assert [r["preference"] for r in slower["relaxed"]] == ["delivery time"]


def test_the_question_fits_the_number_of_options():
    from types import SimpleNamespace as NS

    from app.services.catalog import _ask

    one = NS(dish_name="Chilli Paneer (Special)", restaurant_name="Urban Point 120", price=184, eta_minutes=29)
    assert _ask([one], ["budget"], "Chennai") == (
        "Would you like Chilli Paneer (Special) from Urban Point 120 (Rs 184, about 29 min) instead?"
    )
    assert _ask([one, one], [], "Chennai") == "Which would you prefer?"
    none = _ask([], ["budget"], "Chennai")
    assert (
        "Nothing in Chennai that fits your diet and allergies comes close" in none
        and none.endswith("?")
        and "budget" in none
    )
    assert _ask([], [], "Chennai").endswith("?")
