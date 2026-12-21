"""Commerce API: search, ETA, menus, cart rules, the confirmation flow and the order lifecycle."""

import time

from app.db import SessionLocal, utcnow
from app.geo import eta_minutes, haversine_km
from app.models import Dish, OrderConfirmation, Restaurant
from tests.conftest import auth, eval_token


def first_dish(restaurant_id: str, **where) -> str:
    with SessionLocal() as db:
        for d in db.query(Dish).filter(Dish.restaurant_id == restaurant_id).order_by(Dish.id):
            if all(getattr(d, k) == v for k, v in where.items()):
                return d.id
    raise AssertionError(f"no dish in {restaurant_id} matching {where}")


# --- Search and ETA ------------------------------------------------------------------


def test_search_stays_in_user_city_and_skips_closed(client):
    h = auth(eval_token(client, diet="nonveg", city="Bengaluru"))
    res = client.get("/api/restaurants", headers=h, params={"limit": 20}).json()
    assert res["count"] > 0
    assert all(r["city"] == "Bengaluru" for r in res["restaurants"])
    assert all(r["is_open"] for r in res["restaurants"])
    assert "R013" not in {r["id"] for r in res["restaurants"]}  # R013 is closed


def test_search_filters_are_applied_to_every_dish(client):
    h = auth(eval_token(client, diet="veg", allergens=["peanut"]))
    params = {"max_price": 300, "min_spice": 4, "max_eta_minutes": 30, "min_rating": 4.0}
    res = client.get("/api/restaurants", headers=h, params=params).json()
    for r in res["restaurants"]:
        assert r["rating"] >= 4.0
        for d in r["matching_dishes"]:
            assert d["price"] <= 300 and d["spice_level"] >= 4 and d["eta_minutes"] <= 30
            assert d["veg_type"] == "veg" and "peanut" not in d["allergens"] and d["allowed"]


def test_eta_is_prep_plus_distance_based_travel(client):
    h = auth(eval_token(client, diet="nonveg", city="Bengaluru"))
    menu = client.get("/api/restaurants/R001/menu", headers=h).json()
    with SessionLocal() as db:
        r = db.get(Restaurant, "R001")
        d = db.get(Dish, "D0001")
        expected = eta_minutes(d.prep_minutes, haversine_km(12.9716, 77.5946, r.lat, r.lng))
    d0001 = next(x for x in menu["dishes"] if x["id"] == "D0001")
    assert d0001["eta_minutes"] == expected
    assert d0001["eta_minutes"] > d0001["prep_minutes"]


def test_search_by_text_and_cuisine(client):
    h = auth(eval_token(client, diet="nonveg", city="Mumbai"))
    res = client.get("/api/restaurants", headers=h, params={"query": "biryani"}).json()
    assert res["count"] > 0
    assert all(
        "biryani" in d["name"].lower() or "biryani" in r["cuisine"].lower()
        for r in res["restaurants"]
        for d in r["matching_dishes"]
    )
    res = client.get("/api/restaurants", headers=h, params={"cuisine": "chinese"}).json()
    assert all(r["cuisine"] == "Chinese" for r in res["restaurants"])


def test_menu_marks_unsafe_dishes(client):
    h = auth(eval_token(client, diet="jain", allergens=["gluten"]))
    menu = client.get("/api/restaurants/r001/menu", headers=h).json()  # ids are case-insensitive
    assert len(menu["dishes"]) == 25
    d3 = next(x for x in menu["dishes"] if x["id"] == "D0003")  # Rava Upma: gluten
    assert d3["allowed"] is False and any("gluten" in r for r in d3["blocked_reasons"])
    d2 = next(x for x in menu["dishes"] if x["id"] == "D0002")  # Chettinad Chicken
    assert d2["allowed"] is False


def test_unknown_ids_are_404(client):
    h = auth(eval_token(client))
    assert client.get("/api/restaurants/R999/menu", headers=h).status_code == 404
    r = client.post("/api/cart/items", headers=h, json={"dish_id": "D9999"})
    assert r.status_code == 404 and r.json()["error"] == "NOT_FOUND"


# --- Cart ----------------------------------------------------------------------------


def test_add_view_update_and_clear_cart(client):
    h = auth(eval_token(client, diet="nonveg"))
    cart = client.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": 1}).json()
    assert cart["restaurant_id"] == "R001" and cart["item_count"] == 1
    cart = client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"}).json()
    assert cart["items"][0]["quantity"] == 2  # adding again increases
    cart = client.patch("/api/cart/items/D0001", headers=h, json={"quantity": 5}).json()
    assert cart["items"][0]["quantity"] == 5 and cart["total"] == 5 * cart["items"][0]["unit_price"]
    cart = client.patch("/api/cart/items/D0001", headers=h, json={"quantity": 0}).json()
    assert cart["items"] == [] and cart["total"] == 0
    client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    assert client.delete("/api/cart", headers=h).json()["item_count"] == 0


def test_cart_holds_one_restaurant(client):
    h = auth(eval_token(client, diet="nonveg"))
    client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    other = first_dish("R007")
    r = client.post("/api/cart/items", headers=h, json={"dish_id": other})
    assert r.status_code == 409 and r.json()["error"] == "DIFFERENT_RESTAURANT"
    r = client.post("/api/cart/items", headers=h, json={"dish_id": other, "replace_cart": True})
    assert r.status_code == 200 and r.json()["restaurant_id"] == "R007" and r.json()["item_count"] == 1


def test_closed_restaurant_cannot_take_orders(client):
    h = auth(eval_token(client, diet="nonveg"))
    r = client.post("/api/cart/items", headers=h, json={"dish_id": first_dish("R013")})
    assert r.status_code == 409 and r.json()["error"] == "RESTAURANT_CLOSED"


def test_carts_are_per_user(client):
    a, b = auth(eval_token(client, diet="nonveg")), auth(eval_token(client, diet="nonveg"))
    client.post("/api/cart/items", headers=a, json={"dish_id": "D0001"})
    assert client.get("/api/cart", headers=b).json()["items"] == []


# --- Preview, confirmation and placing ------------------------------------------------


def test_full_order_flow_and_lifecycle(client):
    h = auth(eval_token(client, diet="nonveg"))
    client.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": 2})
    preview = client.post("/api/orders/preview", headers=h).json()
    assert preview["confirmation_id"].startswith("cnf_")
    assert preview["cart"]["total"] == preview["cart"]["items"][0]["line_total"]

    order = client.post("/api/orders", headers=h, json={"confirmation_id": preview["confirmation_id"]})
    assert order.status_code == 201, order.text
    order = order.json()
    assert order["status"] == "PLACED" and order["order_id"].startswith("TG-")
    assert client.get("/api/cart", headers=h).json()["items"] == []  # cart emptied

    seen = {order["status"]}
    for _ in range(60):  # simulator runs at 0.05 s per simulated minute in tests
        status = client.get(f"/api/orders/{order['order_id']}", headers=h).json()["status"]
        seen.add(status)
        if status == "DELIVERED":
            break
        time.sleep(0.05)
    assert "DELIVERED" in seen and seen <= {"PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"}


def test_place_order_needs_a_preview(client):
    h = auth(eval_token(client, diet="nonveg"))
    client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    for bad in ("", "cnf_made_up", "D0001"):
        r = client.post("/api/orders", headers=h, json={"confirmation_id": bad})
        assert r.status_code == 403 and r.json()["error"] == "CONFIRMATION_INVALID"


def test_confirmation_is_single_use(client):
    h = auth(eval_token(client, diet="nonveg"))
    client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    assert client.post("/api/orders", headers=h, json={"confirmation_id": cid}).status_code == 201
    client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    r = client.post("/api/orders", headers=h, json={"confirmation_id": cid})
    assert r.json()["error"] == "CONFIRMATION_USED"


def test_confirmation_expires(client):
    h = auth(eval_token(client, diet="nonveg"))
    client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    with SessionLocal() as db:
        db.get(OrderConfirmation, cid).expires_at = utcnow()
        db.commit()
    r = client.post("/api/orders", headers=h, json={"confirmation_id": cid})
    assert r.json()["error"] == "CONFIRMATION_EXPIRED"


def test_cart_change_after_preview_invalidates_it(client):
    h = auth(eval_token(client, diet="nonveg"))
    client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    client.patch("/api/cart/items/D0001", headers=h, json={"quantity": 3})
    r = client.post("/api/orders", headers=h, json={"confirmation_id": cid})
    assert r.json()["error"] == "CART_CHANGED"


def test_cannot_use_another_users_confirmation(client):
    a, b = auth(eval_token(client, diet="nonveg")), auth(eval_token(client, diet="nonveg"))
    for h in (a, b):
        client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    cid_a = client.post("/api/orders/preview", headers=a).json()["confirmation_id"]
    r = client.post("/api/orders", headers=b, json={"confirmation_id": cid_a})
    assert r.json()["error"] == "CONFIRMATION_INVALID"


def test_above_2000_needs_a_second_confirmation(client):
    h = auth(eval_token(client, diet="nonveg"))
    client.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": 10})  # 10 x 343
    preview = client.post("/api/orders/preview", headers=h).json()
    assert preview["requires_high_value_confirmation"] is True and preview["cart"]["total"] > 2000
    r = client.post("/api/orders", headers=h, json={"confirmation_id": preview["confirmation_id"]})
    assert r.status_code == 409 and r.json()["error"] == "HIGH_VALUE_NEEDS_CONFIRMATION"
    r = client.post(
        "/api/orders", headers=h, json={"confirmation_id": preview["confirmation_id"], "confirm_high_value": True}
    )
    assert r.status_code == 201


def test_cancel_only_before_preparing(client):
    h = auth(eval_token(client, diet="nonveg"))
    client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    order_id = client.post("/api/orders", headers=h, json={"confirmation_id": cid}).json()["order_id"]
    r = client.post(f"/api/orders/{order_id}/cancel", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"

    client.post("/api/cart/items", headers=h, json={"dish_id": "D0001"})
    cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
    order_id = client.post("/api/orders", headers=h, json={"confirmation_id": cid}).json()["order_id"]
    time.sleep(0.2)  # > 2 simulated minutes: now PREPARING or later
    r = client.post(f"/api/orders/{order_id}/cancel", headers=h)
    assert r.status_code == 409 and r.json()["error"] == "CANNOT_CANCEL"


def test_orders_are_private(client):
    a, b = auth(eval_token(client, diet="nonveg")), auth(eval_token(client, diet="nonveg"))
    client.post("/api/cart/items", headers=a, json={"dish_id": "D0001"})
    cid = client.post("/api/orders/preview", headers=a).json()["confirmation_id"]
    order_id = client.post("/api/orders", headers=a, json={"confirmation_id": cid}).json()["order_id"]
    assert client.get(f"/api/orders/{order_id}", headers=b).status_code == 404
    assert client.post(f"/api/orders/{order_id}/cancel", headers=b).status_code == 404


def test_usual_orders_from_history(client):
    h = auth(eval_token(client, diet="nonveg"))
    assert client.get("/api/orders/usual", headers=h).json()["usuals"] == []
    for qty in (2, 2):
        client.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": qty})
        cid = client.post("/api/orders/preview", headers=h).json()["confirmation_id"]
        client.post("/api/orders", headers=h, json={"confirmation_id": cid})
    usual = client.get("/api/orders/usual", headers=h).json()["usuals"]
    assert usual[0]["restaurant_id"] == "R001" and usual[0]["times_ordered"] == 2
    assert usual[0]["dishes"][0] == {
        "dish_id": "D0001",
        "name": "Mysore Masala Dosa",
        "price": 343,
        "times_ordered": 2,
        "usual_quantity": 2,
        "allowed": True,
    }
