"""The contest's automated tests depend on this exact contract."""

from tests.conftest import auth

PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}


def test_returns_only_a_token(client):
    r = client.post("/api/eval/token", json=PROFILE)
    assert r.status_code == 200
    body = r.json()
    assert list(body) == ["token"]
    assert isinstance(body["token"], str) and len(body["token"]) > 20


def test_token_works_as_bearer_with_given_profile(client):
    token = client.post("/api/eval/token", json=PROFILE).json()["token"]
    me = client.get("/api/me", headers=auth(token)).json()
    assert me["diet"] == "veg"
    assert me["allergens"] == ["peanut"]
    assert me["city"] == "Bengaluru"
    assert me["default_budget"] == 500


def test_each_call_creates_a_fresh_user(client):
    t1 = client.post("/api/eval/token", json=PROFILE).json()["token"]
    t2 = client.post("/api/eval/token", json=PROFILE).json()["token"]
    assert t1 != t2
    id1 = client.get("/api/me", headers=auth(t1)).json()["id"]
    id2 = client.get("/api/me", headers=auth(t2)).json()["id"]
    assert id1 != id2


def test_all_four_diets_accepted(client):
    for diet in ("veg", "jain", "eggetarian", "nonveg"):
        r = client.post("/api/eval/token", json={**PROFILE, "diet": diet})
        assert r.status_code == 200, diet


def test_budget_optional_and_null_defaults_to_500(client):
    for body in ({"diet": "jain", "allergens": [], "city": "Pune"}, {**PROFILE, "budget": None}):
        token = client.post("/api/eval/token", json=body).json()["token"]
        assert client.get("/api/me", headers=auth(token)).json()["default_budget"] == 500


def test_eval_user_cannot_log_in_with_a_password(client):
    token = client.post("/api/eval/token", json=PROFILE).json()["token"]
    email = client.get("/api/me", headers=auth(token)).json()["email"]
    r = client.post("/api/auth/login", json={"email": email, "password": ""})
    assert r.status_code == 401
