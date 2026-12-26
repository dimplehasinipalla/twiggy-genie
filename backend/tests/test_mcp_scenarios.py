"""Run every scenario of evals/mcp_scenarios.py against the app in-process, on each test run.

The same suite runs against the live server with `python evals/mcp_scenarios.py --base-url ...`.
"""

import itertools
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))

import mcp_scenarios as suite  # noqa: E402


@pytest.fixture
def mcp_client(client):
    c = suite.Client.__new__(suite.Client)
    c.http = client  # FastAPI's TestClient speaks the same httpx API
    c.ids = itertools.count(1)
    return c


def test_suite_has_at_least_15_scenarios():
    assert len(suite.SCENARIOS) >= 15


@pytest.mark.parametrize("name,what,run", suite.SCENARIOS, ids=[s[0] for s in suite.SCENARIOS])
def test_mcp_scenario(mcp_client, name, what, run, monkeypatch):
    if name == "order_lifecycle":
        # Keep this immediate cancellation inside its window even on busy CI workers.
        # The separate cancel_too_late scenario still exercises the accelerated simulator.
        monkeypatch.setattr("app.services.orders.SIM_SECONDS_PER_MINUTE", 2.0)
    run(mcp_client)
