"""Connections to PostgreSQL and Redis."""
from collections.abc import Iterator
from datetime import datetime

import redis
from sqlalchemy import DateTime, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(engine, expire_on_commit=False)
redis_client = redis.Redis.from_url(settings.redis_url, decode_responses=True)


class Base(DeclarativeBase):
    # Always store dates with their time zone
    type_annotation_map = {datetime: DateTime(timezone=True)}


def get_db() -> Iterator[Session]:
    """One database session per request, always closed afterwards."""
    with SessionLocal() as session:
        yield session
