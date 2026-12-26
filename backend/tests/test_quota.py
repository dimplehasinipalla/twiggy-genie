import asyncio

import httpx
import openai
import pytest

from app.agent import quota
from app.routers.chat import friendly_error


def test_busy_window_is_bounded_and_recovers():
    async def run():
        gate = quota.RequestWindow(2, seconds=0.05)
        now = asyncio.get_running_loop().time
        await asyncio.gather(*(gate.acquire(now() + 1) for _ in range(2)))
        with pytest.raises(quota.ModelBusy) as busy:
            await gate.acquire(now() + 0.001)
        assert friendly_error(busy.value)["code"] == "busy"
        await gate.acquire(now() + 1)
        assert len(gate.starts) == 1

    asyncio.run(run())


@pytest.mark.parametrize("delay,detail,count", [("0", "minute", 3), ("45", "minute", 1), ("0", "per day", 1)])
def test_model_attempts_are_counted_and_bounded(monkeypatch, delay, detail, count):
    gate = quota.RequestWindow(15)
    monkeypatch.setattr(quota, "window", gate)

    async def run():
        def respond(request):
            return httpx.Response(429, headers={"Retry-After": delay}, json={"error": {"message": detail}})

        http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        async with openai.AsyncOpenAI(api_key="test", http_client=http, max_retries=0) as client:
            with pytest.raises(openai.RateLimitError):
                await quota.open_stream(client, messages=[], model="m", stream=True)
        assert len(gate.starts) == count

    asyncio.run(run())


def test_short_rate_limit_recovers(monkeypatch):
    gate = quota.RequestWindow(15)
    monkeypatch.setattr(quota, "window", gate)

    async def run():
        def respond(request):
            if len(gate.starts) == 1:
                return httpx.Response(429, headers={"Retry-After": "0"}, json={"error": {"message": "busy"}})
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, text="data: [DONE]\n\n")

        http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        async with openai.AsyncOpenAI(api_key="test", http_client=http, max_retries=0) as client:
            stream = await quota.open_stream(client, messages=[], model="m", stream=True)
            assert [part async for part in stream] == []
        assert len(gate.starts) == 2

    asyncio.run(run())
