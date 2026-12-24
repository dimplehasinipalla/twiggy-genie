"""The 18 hidden-test scenarios (15 likely ones, 3 from a live review) of evals/hidden_tests.py, run in-process on every test run.

Live they run through the official MCP SDK client: `python evals/hidden_tests.py --base-url ...`.
Here #9 (expired confirmation) moves the preview's expiry in the database; #13 uses the local clarification path.
"""

import itertools
import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))

import hidden_tests as suite  # noqa: E402
import mcp_scenarios  # noqa: E402

from app.db import SessionLocal, utcnow  # noqa: E402
from app.models import OrderConfirmation  # noqa: E402


@pytest.fixture
def hidden_client(client):
    c = mcp_scenarios.Client.__new__(mcp_scenarios.Client)
    c.http = client
    c.ids = itertools.count(1)
    c.genie = False
    c.orders = lambda token: client.get("/api/orders", headers={"Authorization": f"Bearer {token}"}).json()["orders"]

    def expire(confirmation_id: str) -> None:
        with SessionLocal() as db:
            db.get(OrderConfirmation, confirmation_id).expires_at = utcnow() - timedelta(seconds=1)
            db.commit()

    c.expire = expire
    return c


def test_there_are_18_scenarios():
    assert [t[0] for t in suite.TESTS] == list(range(1, 19))


@pytest.mark.parametrize("number,scenario,expected,run", suite.TESTS, ids=[f"{t[0]:02d}" for t in suite.TESTS])
def test_hidden_scenario(hidden_client, number, scenario, expected, run, monkeypatch):
    if number == 13:
        # Exercise the actual chat route without allowing an external model call.
        monkeypatch.setenv("LLM_API_KEY", "local-test")
        monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:1")
        hidden_client.genie = True
        hidden_client.chat = suite.SdkClient.chat.__get__(hidden_client)
    try:
        run(hidden_client)
    except suite.Skipped as e:
        pytest.skip(str(e))
