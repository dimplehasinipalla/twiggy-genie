"""Genie chat endpoint.

POST /api/chat streams the turn as Server-Sent Events (text deltas, tool calls,
tool results, cart and order updates, then a final "done" event with latency,
tool-call count and cost). With ?stream=false it returns the same events as one
JSON document, which the eval script uses.
"""

import json
import logging
from collections.abc import AsyncIterator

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
            log.exception("chat turn failed")
            detail = str(e)
            body = getattr(e, "body", None)  # provider errors (openai.APIStatusError) carry the reason here
            if body and str(body) not in detail:
                detail = f"{detail} {body}"
            yield {"type": "error", "message": f"Genie hit a problem: {type(e).__name__}: {detail[:400]}"}


@router.post("")
async def chat(body: ChatRequest, user: CurrentUser, token: BearerToken, stream: bool = True):
    if not load_config().configured:
        raise HTTPException(503, "Genie is not configured: set LLM_API_KEY on the server.")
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
