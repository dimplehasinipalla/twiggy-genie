import os
import uuid

# Must be set before the app is imported: tests run on an in-memory SQLite database.
os.environ["DATABASE_URL"] = "sqlite:///:memory:"
# Run the order simulator fast: one simulated minute = 0.05 real seconds.
os.environ["SIM_SECONDS_PER_MINUTE"] = "0.05"

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="session")
def client():
    # Entering the context runs the app's startup: create tables + seed the dataset.
    with TestClient(app) as c:
        yield c


@pytest.fixture
def new_user(client):
    """Sign up a fresh user and return (token, user json, email, password)."""
    email = f"user-{uuid.uuid4().hex[:8]}@example.com"
    password = "correct-horse-1"
    r = client.post(
        "/api/auth/signup",
        json={
            "email": email,
            "password": password,
            "name": "Asha",
            "address": "12 MG Road",
            "city": "bangalore",
            "diet": "Vegetarian",
            "allergens": ["Peanuts", "milk"],
            "default_budget": 400,
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    return body["token"], body["user"], email, password


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def eval_token(client, diet="veg", allergens=(), city="Bengaluru", budget=500) -> str:
    body = {"diet": diet, "allergens": list(allergens), "city": city, "budget": budget}
    return client.post("/api/eval/token", json=body).json()["token"]


@pytest.fixture(autouse=True)
def fresh_catalog():
    """Some tests add or close restaurants; read the catalogue again instead of the cached copy."""
    from app.services.catalog import clear_catalog_cache

    clear_catalog_cache()
    yield
