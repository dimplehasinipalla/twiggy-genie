"""The web page's files: what people see when something fails is written for them."""


def test_page_never_shows_raw_errors(client):
    """Friends testing the live site met "Value error, not a valid email address"; the page also
    showed "Failed to fetch", "HTTP 502" and "[object Object]" as they were."""
    js = client.get("/app.js").text
    assert "HTTP ${" not in js
    assert "d.msg" not in js  # validator wording is mapped to FIELD_HELP
    assert js.count("await fetch(") == 1  # every call goes through request(), which words the errors


def test_signup_refusals_name_the_field_the_page_explains(client):
    body = {"email": "abc@gmail", "password": "short", "city": "Pune", "diet": "veg", "default_budget": -1}
    r = client.post("/api/auth/signup", json=body)
    assert r.status_code == 422
    js = client.get("/app.js").text
    fields = {d["loc"][1] for d in r.json()["detail"]}
    assert fields == {"email", "password", "default_budget"}
    assert all(f"  {f}: " in js for f in fields)


def test_tab_icon_is_served(client):
    assert 'href="/favicon.svg"' in client.get("/").text
    r = client.get("/favicon.svg")
    assert r.status_code == 200 and "svg" in r.headers["content-type"]
