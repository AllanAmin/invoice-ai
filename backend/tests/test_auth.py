from datetime import datetime, timedelta, timezone

import jwt

from app.config import settings
from tests.conftest import PASSWORD


def login(client, email="reviewer@example.com", password=PASSWORD):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_login_then_me(client, user):
    response = login(client, email="Reviewer@Example.com")  # capital letters do not matter
    assert response.status_code == 200
    assert "password" not in response.text
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/api/auth/me").json()["email"] == user.email


def test_password_is_stored_hashed(user):
    assert PASSWORD not in user.password_hash
    assert user.password_hash.startswith("$argon2id$")


def test_wrong_password_and_unknown_email_look_the_same(client, user):
    wrong = login(client, password="wrong")
    unknown = login(client, email="nobody@example.com")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_me_requires_login(client):
    assert client.get("/api/auth/me").status_code == 401


def test_logout(client, user):
    login(client)
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401


def test_forged_and_expired_tokens_are_rejected(client, user):
    now = datetime.now(timezone.utc)
    claims = {"sub": str(user.id), "exp": now + timedelta(hours=1)}
    forged = jwt.encode(claims, "x" * 40, algorithm="HS256")
    expired = jwt.encode({**claims, "exp": now - timedelta(minutes=1)}, settings.jwt_secret, algorithm="HS256")
    for token in (forged, expired, "nonsense"):
        client.cookies.set("session", token)
        assert client.get("/api/auth/me").status_code == 401


def test_blocked_after_five_failures(client, user):
    for _ in range(5):
        assert login(client, password="wrong").status_code == 401
    assert login(client).status_code == 429  # even the right password has to wait


def test_successful_login_resets_the_counter(client, user):
    for _ in range(4):
        login(client, password="wrong")
    assert login(client).status_code == 200
    assert login(client, password="wrong").status_code == 401


def test_disabled_user_cannot_log_in_or_continue(client, user, db):
    login(client)
    user.is_active = False
    db.commit()
    assert client.get("/api/auth/me").status_code == 401
    assert login(client).status_code == 401
