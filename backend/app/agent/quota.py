"""One rolling model-request quota shared by chats in the same worker."""

import asyncio
import os
import time
from collections import deque
from email.utils import parsedate_to_datetime

import openai


class ModelBusy(Exception):
    status_code = 429


class RequestWindow:
    def __init__(self, limit, seconds=60):
        self.limit = limit
        self.seconds = seconds
        self.starts = deque()
        self.lock = asyncio.Lock()
        self.resume = 0.0

    async def acquire(self, deadline):
        # FIFO waiters. Cancellation while waiting consumes no slot.
        try:
            async with asyncio.timeout_at(deadline):
                async with self.lock:
                    while True:
                        now = asyncio.get_running_loop().time()
                        while self.starts and self.starts[0] + self.seconds <= now:
                            self.starts.popleft()
                        ready = self.resume
                        if len(self.starts) >= self.limit:
                            ready = max(ready, self.starts[0] + self.seconds)
                        if ready <= now < deadline:
                            self.starts.append(now)
                            return
                        if ready >= deadline:
                            raise ModelBusy
                        await asyncio.sleep(ready - now)
        except TimeoutError as exc:
            raise ModelBusy from exc


window = RequestWindow(max(1, int(os.getenv("LLM_RPM", "15"))))


def retry_delay(value, fallback):
    if not value:
        return fallback
    try:
        return max(0, float(value))
    except ValueError:
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError):
            return fallback


async def open_stream(client, **kwargs):
    """Retry only opening the model stream. Never replay tokens or MCP operations."""
    create = client.chat.completions.create
    if not isinstance(client, openai.AsyncOpenAI):  # Offline scripted clients have no provider quota.
        return await create(**kwargs)
    clock = asyncio.get_running_loop().time
    deadline = clock() + 20
    for attempt in range(3):
        await window.acquire(deadline)
        try:
            return await create(**kwargs)
        except openai.RateLimitError as exc:
            detail = f"{exc.body} {exc}".lower()
            if "perday" in detail or "per day" in detail:
                raise
            delay = retry_delay(exc.response.headers.get("retry-after"), 2 ** (attempt + 1))
            window.resume = max(window.resume, clock() + delay)
            if attempt == 2 or window.resume >= deadline:
                raise
        except (openai.APIConnectionError, openai.InternalServerError):
            if attempt == 2 or clock() + 2**attempt >= deadline:
                raise
            await asyncio.sleep(2**attempt)
