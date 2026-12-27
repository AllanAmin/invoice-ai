"""Tests use their own database and Redis number, so real data is never touched."""
import os
import tempfile

from sqlalchemy import create_engine, make_url, text

# Two test runs at the same time need different numbers: TEST_RUN=1, TEST_RUN=2 ...
RUN = int(os.getenv("TEST_RUN", "0"))
TEST_DB = f"invoice_ai_test_{RUN}"

real_url = make_url(os.environ["DATABASE_URL"])
test_url = real_url.set(database=TEST_DB)
os.environ["DATABASE_URL"] = test_url.render_as_string(hide_password=False)
os.environ["GEMINI_API_KEY"] = ""  # tests never use the real AI
os.environ["STORAGE_DIR"] = tempfile.mkdtemp()
os.environ["REDIS_URL"] = os.environ["REDIS_URL"].rsplit("/", 1)[0] + f"/{15 - RUN}"

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import SessionLocal, engine, redis_client  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.security import hash_password  # noqa: E402

PASSWORD = "test-password-123"


@pytest.fixture(scope="session", autouse=True)
def test_database():
    admin = create_engine(real_url, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
        connection.execute(text(f"CREATE DATABASE {TEST_DB}"))
    command.upgrade(Config("alembic.ini"), "head")
    yield
    engine.dispose()
    with admin.connect() as connection:
        connection.execute(text(f"DROP DATABASE {TEST_DB} WITH (FORCE)"))
    admin.dispose()


@pytest.fixture(autouse=True)
def clean():
    redis_client.flushdb()
    with SessionLocal() as db:
        db.execute(text("TRUNCATE users RESTART IDENTITY CASCADE"))
        db.commit()


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture
def user(db):
    row = User(email="reviewer@example.com", password_hash=hash_password(PASSWORD))
    db.add(row)
    db.commit()
    return row


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client
