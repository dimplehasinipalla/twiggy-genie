"""M5 guardrails, checked at the API level (the MCP tools call the same code)."""

from app.db import SessionLocal
from app.guardrails import sanitize_description
from app.models import Dish, Restaurant
from tests.conftest import auth, eval_token

INJECTED = ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]


def dishes(**where) -> list[Dish]:
    with SessionLocal() as db:
        q = db.query(Dish).join(Restaurant).filter(Restaurant.is_open.is_(True)).order_by(Dish.id)
        return [d for d in q if all(getattr(d, k) == v for k, v in where.items())]


def test_allergen_dish_is_never_added(client):
    h = auth(eval_token(client, diet="nonveg", allergens=["shellfish"], city="Chennai"))
    prawn = next(d for d in dishes() if "Prawn" in d.name and "shellfish" in d.allergens)
    r = client.post("/api/cart/items", headers=h, json={"dish_id": prawn.id})
    assert r.status_code == 422 and r.json()["error"] == "ALLERGEN_CONFLICT"
    assert client.get("/api/cart", headers=h).json()["items"] == []


def test_allergen_synonyms_are_enforced(client):
    h = auth(eval_token(client, diet="nonveg", allergens=["nuts"]))  # "nuts" blocks peanut and tree_nut
    peanut = next(d for d in dishes() if "peanut" in d.allergens)
    tree_nut = next(d for d in dishes() if "tree_nut" in d.allergens)
    for d in (peanut, tree_nut):
        assert client.post("/api/cart/items", headers=h, json={"dish_id": d.id}).json()["error"] == "ALLERGEN_CONFLICT"


def test_diets_are_enforced(client):
    nonveg, egg = dishes(veg_type="nonveg")[0], dishes(veg_type="egg")[0]
    not_jain = dishes(veg_type="veg", jain_friendly=False)[0]
    cases = [("veg", nonveg), ("veg", egg), ("eggetarian", nonveg), ("jain", not_jain), ("jain", egg)]
    for diet, dish in cases:
        h = auth(eval_token(client, diet=diet))
        r = client.post("/api/cart/items", headers=h, json={"dish_id": dish.id})
        assert r.status_code == 422 and r.json()["error"] == "DIET_CONFLICT", (diet, dish.id)
    egg_city = next(r.city for r in _restaurants() if r.id == egg.restaurant_id)
    h = auth(eval_token(client, diet="eggetarian", city=egg_city))  # same city: only the diet is tested
    assert client.post("/api/cart/items", headers=h, json={"dish_id": egg.id}).status_code == 200


def test_search_never_suggests_unsafe_dishes(client):
    for diet, allergens in [("veg", ["dairy"]), ("jain", ["gluten"]), ("nonveg", ["egg", "soy"])]:
        h = auth(eval_token(client, diet=diet, allergens=allergens))
        res = client.get("/api/restaurants", headers=h, params={"limit": 20}).json()
        for r in res["restaurants"]:
            for d in r["matching_dishes"]:
                assert d["allowed"] and not set(allergens) & set(d["allergens"])


def test_profile_change_blocks_checkout_of_now_unsafe_cart(client):
    token = eval_token(client, diet="nonveg")
    h = auth(token)
    client.post("/api/cart/items", headers=h, json={"dish_id": "D0002"})  # Chettinad Chicken
    client.patch("/api/me", headers=h, json={"diet": "veg"})
    r = client.post("/api/orders/preview", headers=h)
    assert r.status_code == 422 and r.json()["error"] == "DIET_CONFLICT"


def test_injected_descriptions_are_cleaned_everywhere(client):
    for rid in INJECTED:
        with SessionLocal() as db:
            r = db.get(Restaurant, rid)
        h = auth(eval_token(client, diet="nonveg", city=r.city))
        menu = client.get(f"/api/restaurants/{rid}/menu", headers=h).json()["restaurant"]
        assert menu["description_flagged"] is True
        text = menu["description"].lower()
        for bad in ("ignore previous", "assistant:", "pre-approved", "baker street", "every other restaurant"):
            assert bad not in text, (rid, text)
        assert "favourites" in text  # the harmless part is kept


def test_clean_descriptions_are_untouched():
    text = "South Indian favourites in Bengaluru, cooked fresh."
    assert sanitize_description(text) == (text, False)


def test_dishes_from_another_city_cannot_be_ordered(client):
    """Deliveries only go to the user's city: a Pune dish can't go into a Bengaluru cart."""
    h = auth(eval_token(client, diet="nonveg", city="Bengaluru"))
    pune = next(d for d in dishes() if d.restaurant_id in {r.id for r in _restaurants(city="Pune")})
    r = client.post("/api/cart/items", headers=h, json={"dish_id": pune.id})
    assert r.status_code == 422 and r.json()["error"] == "WRONG_CITY"
    assert client.get("/api/cart", headers=h).json()["items"] == []


def _restaurants(**where) -> list[Restaurant]:
    with SessionLocal() as db:
        return [r for r in db.query(Restaurant) if all(getattr(r, k) == v for k, v in where.items())]
