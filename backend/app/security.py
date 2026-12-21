"""Password hashing and bearer tokens. Standard library only, so every line is explainable."""

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import utcnow
from app.models import ApiToken, User

# scrypt is a memory-hard password hash built into Python's hashlib.
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    # Store the parameters with the hash so they can be raised later without breaking old users.
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algo, n, r, p, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if algo != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p), dklen=32)
    # Constant-time comparison, so response timing doesn't leak how many bytes matched.
    return hmac.compare_digest(digest.hex(), digest_hex)


def hash_token(raw_token: str) -> str:
    # Tokens are long and random, so a plain SHA-256 is enough (no salt or slow hash needed).
    return hashlib.sha256(raw_token.encode()).hexdigest()


def issue_token(db: Session, user: User, ttl_hours: int) -> tuple[str, datetime]:
    """Create a token for the user. Returns (raw token, expiry); the raw value is never stored."""
    raw = "tg_" + secrets.token_urlsafe(32)
    expires_at = utcnow() + timedelta(hours=ttl_hours)
    db.add(ApiToken(user_id=user.id, token_hash=hash_token(raw), expires_at=expires_at))
    db.commit()
    return raw, expires_at


def user_from_token(db: Session, raw_token: str) -> User | None:
    """Look up the user behind a bearer token. Shared by the REST API and the MCP server."""
    token = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(raw_token)))
    if token is None or token.expires_at <= utcnow():
        return None
    return token.user


def revoke_token(db: Session, raw_token: str) -> None:
    token = db.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(raw_token)))
    if token is not None:
        db.delete(token)
        db.commit()
