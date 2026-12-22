import asyncio

import httpx

from app import keepalive


def test_url_comes_from_render(monkeypatch):
    monkeypatch.delenv("KEEPALIVE_URL", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    assert keepalive.keepalive_url() is None
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://twiggy.onrender.com/")
    assert keepalive.keepalive_url() == "https://twiggy.onrender.com/health"


def test_pings_repeatedly_and_survives_errors(monkeypatch):
    calls = []

    async def fake_get(self, url):
        calls.append(url)
        if len(calls) == 1:
            raise httpx.ConnectError("down")
        return httpx.Response(200)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    async def go():
        task = asyncio.create_task(keepalive.keep_awake("http://x/health", interval=0.01))
        for _ in range(500):  # creating the client (SSL setup) can take a moment
            if len(calls) >= 3:
                break
            await asyncio.sleep(0.01)
        task.cancel()

    asyncio.run(go())
    assert len(calls) >= 3  # the failed first ping didn't stop it
