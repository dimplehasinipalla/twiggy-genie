"""Genie chat endpoint.

POST /api/chat streams the turn as Server-Sent Events (text deltas, tool calls,
tool results, cart and order updates, then a final "done" event with latency,
tool-call count and cost). With ?stream=false it returns the same events as one
JSON document, which the eval script uses.
"""

import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import openai
from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent.genie import run_turn
from app.agent.llm import load_config
from app.db import SessionLocal
from app.deps import BearerToken, CurrentUser, DbSession
from app.models import ChatSession, User

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/chat", tags=["genie"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None


async def _events(user_id: int, token: str, body: ChatRequest) -> AsyncIterator[dict]:
    # A fresh DB session for the whole stream: the request's session closes when the handler returns.
    with SessionLocal() as db:
        user = db.get(User, user_id)
        try:
            async for event in run_turn(db, user, token, body.message, body.session_id):
                yield event
        except Exception as e:  # report LLM/provider failures to the UI instead of a broken stream
            # Full details (provider message, quota names) go to the server log only; the user
            # gets a short, friendly message they can act on.
            log.exception("chat turn failed: %s", getattr(e, "body", None) or e)
            yield friendly_error(e)


BUSY = "Genie is busy cooking up lots of orders right now. Please try again in a minute."
UNREACHABLE = "Genie couldn't reach its kitchen just now. Please try again."
FAILED = "Sorry, something went wrong on our side. Please try that again."
RESTING = "Genie is resting right now. You can still browse restaurants and order through the MCP tools."
CLOSED = (
    "Genie has taken so many orders today that its kitchen is closed for now. "
    "It opens again {time} IST. Thanks for your patience!"
)


def reopens_at(now: datetime | None = None) -> str:
    """When a provider's daily quota resets (midnight Pacific time), in Indian time,
    e.g. 'today at 1:30 PM' or 'tomorrow at 1:30 PM'."""
    now = now or datetime.now(UTC)
    pacific = now.astimezone(ZoneInfo("America/Los_Angeles"))
    midnight = (pacific + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    india = ZoneInfo("Asia/Kolkata")
    reset = midnight.astimezone(india)
    day = "today" if reset.date() == now.astimezone(india).date() else "tomorrow"
    return f"{day} at {reset.strftime('%I:%M %p').lstrip('0')}"


def _is_daily_quota(e: Exception) -> bool:
    """A per-day cap (waiting a minute will not help) rather than a per-minute one."""
    detail = f"{getattr(e, 'body', '')} {e}".lower()
    return "perday" in detail or "per day" in detail


def friendly_error(e: Exception) -> dict:
    """Map a provider/agent failure to a message fit for users (and evaluators)."""
    status = getattr(e, "status_code", None)
    if isinstance(e, openai.RateLimitError) or status == 429:
        if _is_daily_quota(e):
            return {"type": "error", "code": "closed", "message": CLOSED.format(time=reopens_at())}
        return {"type": "error", "code": "busy", "message": BUSY}
    if isinstance(e, openai.APIConnectionError | openai.APITimeoutError) or (status and status >= 500):
        return {"type": "error", "code": "unreachable", "message": UNREACHABLE}
    return {"type": "error", "code": "failed", "message": FAILED}


@router.post("")
async def chat(body: ChatRequest, user: CurrentUser, token: BearerToken, stream: bool = True):
    if not load_config().configured:
        log.warning("chat requested but LLM_API_KEY is not set")
        raise HTTPException(503, RESTING)
    events = _events(user.id, token, body)
    if not stream:
        collected = [e async for e in events]
        done = next((e for e in collected if e["type"] == "done"), None)
        error = next((e for e in collected if e["type"] == "error"), None)
        return {"reply": done["reply"] if done else None, "error": error, "events": collected}

    async def sse() -> AsyncIterator[str]:
        async for event in events:
            yield f"data: {json.dumps(event, default=str)}\n\n"

    return StreamingResponse(sse(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.get("/{session_id}")
def history(session_id: str, user: CurrentUser, db: DbSession) -> dict:
    """The visible part of a conversation (user and assistant text), to restore the chat after a reload."""
    chat = db.get(ChatSession, session_id)
    if chat is None or chat.user_id != user.id:
        raise HTTPException(404, "No such chat")
    visible = [
        {"role": m["role"], "content": m["content"]}
        for m in chat.messages
        if m["role"] in ("user", "assistant") and m.get("content")
    ]
    return {"session_id": chat.id, "messages": visible}
