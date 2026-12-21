from app.db import SessionLocal
from app.models import Dish, Restaurant
from app.seed import seed


def test_dataset_loaded(client):
    health = client.get("/health").json()
    assert health == {"status": "ok", "restaurants": 120, "dishes": 3000}


def test_ids_kept_from_dataset(client):
    # The contest's tests call get_menu on R001 and add_to_cart with D0001.
    with SessionLocal() as db:
        r001 = db.get(Restaurant, "R001")
        d0001 = db.get(Dish, "D0001")
    assert r001.name == "Chaat Hub 1" and r001.city == "Bengaluru"
    assert d0001.restaurant_id == "R001" and d0001.name == "Mysore Masala Dosa"
    assert d0001.allergens == []


def test_seed_is_idempotent(client):
    with SessionLocal() as db:
        assert seed(db) == {"restaurants_added": 0, "dishes_added": 0, "demo_users_added": 0}


def test_demo_logins_work(client):
    from app.seed import DEMO_PASSWORD, DEMO_USERS

    for u in DEMO_USERS:
        r = client.post("/api/auth/login", json={"email": u["email"], "password": DEMO_PASSWORD})
        assert r.status_code == 200 and r.json()["user"]["diet"] == u["diet"]
