"""Keep a free Render instance awake.

Render's free plan stops an instance after 15 minutes without incoming requests, and the
next request then waits about 50 seconds while it starts again. The contest's tests and
reviewers hit /mcp and the web app at any time, so the app pings its own public URL
(Render sets RENDER_EXTERNAL_URL) every few minutes. That request goes through Render's
proxy, so it counts as traffic. Off when the variable isn't set (local runs, tests).
"""

import asyncio
import logging
import os

import httpx

log = logging.getLogger(__name__)
INTERVAL_SECONDS = float(os.getenv("KEEPALIVE_SECONDS", "600"))


def keepalive_url() -> str | None:
    base = os.getenv("KEEPALIVE_URL") or os.getenv("RENDER_EXTERNAL_URL")
    return f"{base.rstrip('/')}/health" if base else None


async def keep_awake(url: str, interval: float = INTERVAL_SECONDS) -> None:
    async with httpx.AsyncClient(timeout=30) as client:
        while True:
            await asyncio.sleep(interval)
            try:
                await client.get(url)
            except Exception as e:  # a missed ping is harmless; try again next time
                log.warning("keep-alive ping failed: %s", e)
