"""The web app's Browse menu: the searches it makes, and adding a dish by hand.

The panel has no API of its own: it calls the same search, menu and cart endpoints as
everything else, so these check that each filter it offers keeps the user's hard rules.
"""

from tests.conftest import auth, eval_token

# Every filter combination the panel can send (cuisine chip, price, time, rating, spice, veg only).
PANEL_FILTERS = [
    {},
    {"cuisine": "South Indian"},
    {"query": "paneer"},
    {"max_price": 150},
    {"max_eta_minutes": 30, "min_rating": 4.5},
    {"max_spice": 2},
    {"min_spice": 3, "max_price": 250},
    {"veg_only": "true"},
]


def _browse(client, token, **params):
    r = client.get("/api/restaurants", headers=auth(token), params={"limit": 20, **params})
    assert r.status_code == 200, r.text
    return r.json()


def test_every_panel_filter_keeps_diet_and_allergies(client):
    for diet, allergens, city in [
        ("veg", ["peanut"], "Chennai"),
        ("jain", ["dairy"], "Mumbai"),
        ("nonveg", ["shellfish"], "Pune"),
    ]:
        token = eval_token(client, diet=diet, allergens=allergens, city=city)
        for params in PANEL_FILTERS:
            for r in _browse(client, token, **params)["restaurants"]:
                assert r["city"] == city and r["is_open"]
                for d in r["matching_dishes"]:
                    assert d["allowed"] and not set(d["allergens"]) & set(allergens), (params, d)
                    if diet == "veg":
                        assert d["veg_type"] == "veg"
                    if diet == "jain":
                        assert d["jain_friendly"]
                    if params.get("veg_only"):
                        assert d["veg_type"] == "veg"
                    if "max_spice" in params:
                        assert d["spice_level"] <= params["max_spice"]
                    if "max_price" in params:
                        assert d["price"] <= params["max_price"]


def test_full_menu_marks_what_is_hidden_and_why(client):
    token = eval_token(client, diet="veg", allergens=["dairy"], city="Bengaluru")
    r = _browse(client, token)["restaurants"][0]
    menu = client.get(f"/api/restaurants/{r['id']}/menu", headers=auth(token)).json()
    hidden = [d for d in menu["dishes"] if not d["allowed"]]
    assert all(d["blocked_reasons"] for d in hidden)
    for d in menu["dishes"]:
        if d["veg_type"] != "veg" or "dairy" in d["allergens"]:
            assert not d["allowed"]


def test_adding_by_hand_obeys_the_same_rules(client):
    token = eval_token(client, diet="veg", allergens=["peanut"], city="Chennai", budget=300)
    rs = _browse(client, token)["restaurants"]
    first, second = rs[0]["matching_dishes"][0], rs[1]["matching_dishes"][0]
    assert (
        client.post("/api/cart/items", headers=auth(token), json={"dish_id": first["id"], "quantity": 1}).status_code
        == 200
    )

    # Another restaurant: refused with a message the panel shows as it is, then "Start a new cart".
    r = client.post("/api/cart/items", headers=auth(token), json={"dish_id": second["id"], "quantity": 1})
    assert r.status_code == 409 and r.json()["error"] == "DIFFERENT_RESTAURANT"
    assert "replace_cart" not in r.json()["message"]
    r = client.post(
        "/api/cart/items", headers=auth(token), json={"dish_id": second["id"], "quantity": 1, "replace_cart": True}
    )
    assert [i["dish_id"] for i in r.json()["items"]] == [second["id"]]

    # A saved limit refuses an add that goes over it.
    client.put("/api/cart/limit", headers=auth(token), json={"limit": second["price"]})
    r = client.post("/api/cart/items", headers=auth(token), json={"dish_id": second["id"], "quantity": 1})
    assert r.status_code == 409 and r.json()["error"] == "NOT_CHANGED_OVER_LIMIT"
    assert r.json()["message"].endswith("Your cart is unchanged.")


def test_the_page_has_the_browse_menu(client):
    page = client.get("/").text
    assert 'id="browse"' in page and 'id="browse-dialog"' in page
    assert "setupBrowse()" in client.get("/app.js").text
