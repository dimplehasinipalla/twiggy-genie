from tests.conftest import auth


def test_signup_normalises_profile(new_user):
    _, user, email, _ = new_user
    assert user["email"] == email
    assert user["city"] == "Bengaluru"  # "bangalore" -> canonical name
    assert user["diet"] == "veg"  # "Vegetarian" -> veg
    assert user["allergens"] == ["dairy", "peanut"]  # synonyms mapped, sorted
    assert user["default_budget"] == 400
    # No coordinates given -> city centre
    assert (user["lat"], user["lng"]) == (12.9716, 77.5946)


def test_password_is_not_returned_or_stored_plain(client, new_user):
    token, user, _, password = new_user
    assert "password" not in user and "password_hash" not in user
    me = client.get("/api/me", headers=auth(token)).json()
    assert password not in str(me)


def test_duplicate_email_rejected(client, new_user):
    _, _, email, _ = new_user
    r = client.post(
        "/api/auth/signup",
        json={"email": email.upper(), "password": "another-pass", "city": "Pune", "diet": "veg"},
    )
    assert r.status_code == 409


def test_login_and_me(client, new_user):
    _, _, email, password = new_user
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200
    token = r.json()["token"]
    assert client.get("/api/me", headers=auth(token)).json()["email"] == email


def test_login_wrong_password(client, new_user):
    _, _, email, _ = new_user
    r = client.post("/api/auth/login", json={"email": email, "password": "wrong-password"})
    assert r.status_code == 401


def test_me_requires_valid_token(client):
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers=auth("tg_not-a-real-token")).status_code == 401


def test_logout_revokes_token(client, new_user):
    token, *_ = new_user
    assert client.post("/api/auth/logout", headers=auth(token)).status_code == 204
    assert client.get("/api/me", headers=auth(token)).status_code == 401


def test_update_profile(client, new_user):
    token, *_ = new_user
    r = client.patch(
        "/api/me",
        headers=auth(token),
        json={"diet": "jain", "allergens": ["nuts"], "city": "Mumbai", "name": None},
    )
    assert r.status_code == 200, r.text
    me = r.json()
    assert me["diet"] == "jain"
    assert me["allergens"] == ["peanut", "tree_nut"]  # "nuts" blocks both, the safer reading
    assert me["city"] == "Mumbai"
    assert (me["lat"], me["lng"]) == (19.0760, 72.8777)  # moved to the new city's centre
    assert me["name"] == "Asha"  # explicit null leaves the field unchanged


def test_invalid_profile_values_rejected(client):
    base = {"email": "x@example.com", "password": "long-enough", "city": "Pune", "diet": "veg"}
    assert client.post("/api/auth/signup", json={**base, "diet": "carnivore"}).status_code == 422
    assert client.post("/api/auth/signup", json={**base, "city": "Atlantis"}).status_code == 422
    assert client.post("/api/auth/signup", json={**base, "password": "short"}).status_code == 422


def test_users_are_isolated(client, new_user):
    token_a, user_a, *_ = new_user
    r = client.post("/api/eval/token", json={"diet": "nonveg", "allergens": [], "city": "Delhi"})
    token_b = r.json()["token"]
    assert client.get("/api/me", headers=auth(token_a)).json()["id"] == user_a["id"]
    assert client.get("/api/me", headers=auth(token_b)).json()["id"] != user_a["id"]
