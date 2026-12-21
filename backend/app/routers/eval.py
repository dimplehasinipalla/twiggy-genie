"""POST /api/eval/token: the contest's required test-token endpoint.

Contract (do not change): the body is a profile
{"diet": "veg" | "jain" | "eggetarian" | "nonveg", "allergens": [...], "city": "...", "budget": 500}.
It creates a fresh user with that profile and returns {"token": "..."}, which works
as the bearer token for /mcp and for every /api route.
"""

import uuid

from fastapi import APIRouter

from app.config import EVAL_TOKEN_TTL_HOURS
from app.deps import DbSession
from app.models import User
from app.profiles import CITY_CENTRES
from app.schemas import EvalTokenRequest, EvalTokenResponse
from app.security import issue_token

router = APIRouter(prefix="/api/eval", tags=["eval"])


@router.post("/token", response_model=EvalTokenResponse)
def eval_token(body: EvalTokenRequest, db: DbSession) -> EvalTokenResponse:
    lat, lng = CITY_CENTRES[body.city]
    user = User(
        # A fresh user every call, so test runs never share carts or orders.
        email=f"eval-{uuid.uuid4().hex}@eval.twiggy.local",
        password_hash=None,  # token-only account
        name="Eval user",
        address=f"{body.city} city centre",
        city=body.city,
        lat=lat,
        lng=lng,
        diet=body.diet,
        allergens=body.allergens,
        default_budget=body.budget if body.budget is not None else 500,
        is_eval=True,
    )
    db.add(user)
    db.commit()
    token, _ = issue_token(db, user, EVAL_TOKEN_TTL_HOURS)
    return EvalTokenResponse(token=token)
