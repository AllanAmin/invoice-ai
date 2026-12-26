"""Login, logout, and "who am I"."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db, redis_client
from app.models import User
from app.security import COOKIE_NAME, DUMMY_HASH, create_token, current_user, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class UserOut(BaseModel):
    """What the browser may see. The password hash is not here on purpose."""

    model_config = ConfigDict(from_attributes=True)
    id: int
    email: str
    role: str


@router.post("/login", response_model=UserOut)
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    email = body.email.lower()
    ip = request.client.host if request.client else "unknown"
    key = f"login-failed:{ip}:{email}"

    # Count this attempt first, so parallel guesses cannot slip past the limit.
    with redis_client.pipeline() as pipe:
        pipe.incr(key)
        pipe.expire(key, settings.login_block_seconds, nx=True)
        attempts = pipe.execute()[0]
    if attempts > settings.max_failed_logins:
        raise HTTPException(429, "Too many failed logins. Try again later.")

    user = db.scalar(select(User).where(User.email == email))
    password_ok = verify_password(body.password, user.password_hash if user else DUMMY_HASH)
    if user is None or not password_ok or not user.is_active:
        raise HTTPException(401, "Wrong email or password")

    redis_client.delete(key)
    response.set_cookie(
        COOKIE_NAME,
        create_token(user.id),
        max_age=settings.token_minutes * 60,
        httponly=True,  # JavaScript cannot read it
        samesite="strict",  # other websites cannot use it
        secure=settings.cookie_secure,
    )
    return user


@router.post("/logout", status_code=204)
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user
