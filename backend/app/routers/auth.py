"""Sign up, log in, log out and the user's own profile."""

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import TOKEN_TTL_HOURS
from app.deps import BearerToken, CurrentUser, DbSession
from app.models import User
from app.profiles import CITY_CENTRES
from app.schemas import AuthResponse, LoginRequest, ProfileUpdate, SignupRequest, UserOut
from app.security import hash_password, issue_token, revoke_token, verify_password

router = APIRouter(prefix="/api", tags=["auth"])


def _auth_response(db: Session, user: User) -> AuthResponse:
    token, expires_at = issue_token(db, user, TOKEN_TTL_HOURS)
    return AuthResponse(token=token, expires_at=expires_at, user=UserOut.model_validate(user))


@router.post("/auth/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def signup(body: SignupRequest, db: DbSession) -> AuthResponse:
    if db.scalar(select(User).where(User.email == body.email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")

    # No geocoding: without coordinates we deliver to the city centre.
    centre_lat, centre_lng = CITY_CENTRES[body.city]
    user = User(
        email=body.email,
        password_hash=hash_password(body.password),
        name=body.name,
        address=body.address,
        city=body.city,
        lat=body.lat if body.lat is not None else centre_lat,
        lng=body.lng if body.lng is not None else centre_lng,
        diet=body.diet,
        allergens=body.allergens,
        default_budget=body.default_budget,
    )
    db.add(user)
    db.commit()
    return _auth_response(db, user)


@router.post("/auth/login", response_model=AuthResponse)
def login(body: LoginRequest, db: DbSession) -> AuthResponse:
    user = db.scalar(select(User).where(User.email == body.email.strip().lower()))
    # Same message whether the email or the password is wrong, so emails can't be probed.
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong email or password")
    return _auth_response(db, user)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(token: BearerToken, db: DbSession) -> None:
    revoke_token(db, token)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> User:
    return user


@router.patch("/me", response_model=UserOut)
def update_me(body: ProfileUpdate, user: CurrentUser, db: DbSession) -> User:
    # Only fields the client actually sent; an explicit null means "leave unchanged".
    changes = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    # Moving city without new coordinates: move the delivery point to the new city's centre.
    if "city" in changes and "lat" not in changes and "lng" not in changes:
        changes["lat"], changes["lng"] = CITY_CENTRES[changes["city"]]
    for field, value in changes.items():
        setattr(user, field, value)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user
