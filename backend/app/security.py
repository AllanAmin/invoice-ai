"""Password hashing, login tokens, and the "who is logged in?" check."""
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Cookie, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import User

COOKIE_NAME = "session"
_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


# Checked when the email is unknown, so both cases take equally long and
# an attacker cannot tell which emails exist.
DUMMY_HASH = hash_password("not-a-real-password")


def create_token(user_id: int) -> str:
    expires = datetime.now(timezone.utc) + timedelta(minutes=settings.token_minutes)
    return jwt.encode({"sub": str(user_id), "exp": expires}, settings.jwt_secret, algorithm="HS256")


def current_user(session: str | None = Cookie(default=None), db: Session = Depends(get_db)) -> User:
    """Add this to an endpoint to make it require login."""
    denied = HTTPException(status_code=401, detail="Please log in")
    if not session:
        raise denied
    try:
        payload = jwt.decode(
            session, settings.jwt_secret, algorithms=["HS256"], options={"require": ["sub", "exp"]}
        )
        user = db.get(User, int(payload["sub"]))
    except (jwt.InvalidTokenError, ValueError):
        raise denied from None
    if user is None or not user.is_active:
        raise denied
    return user
