"""Creates the first admin from .env. Does nothing if that email already exists."""
from sqlalchemy import select

from app.config import settings
from app.db import SessionLocal
from app.models import User
from app.security import hash_password


def seed_admin() -> None:
    email = settings.admin_email.lower()
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.email == email)) is None:
            db.add(User(email=email, password_hash=hash_password(settings.admin_password), role="admin"))
            db.commit()
            print("Admin account created")


if __name__ == "__main__":
    seed_admin()
