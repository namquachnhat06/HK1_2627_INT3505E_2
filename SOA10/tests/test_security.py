import sqlite3
import time
from contextlib import closing

import jwt
import pytest

from app import _resolve_sqlite_path, app, init_db


def _make_token(sub="user-1", exp_offset=300, secret=None, include_sub=True, include_exp=True):
    payload = {}
    if include_sub:
        payload["sub"] = sub
    if include_exp:
        payload["exp"] = int(time.time()) + exp_offset
    return jwt.encode(payload, secret or app.config["JWT_SECRET"], algorithm="HS256")


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_items.db"
    monkeypatch.setitem(app.config, "DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    app.config["TESTING"] = True
    init_db()
    with app.test_client() as test_client:
        yield test_client


def test_debug_disabled_and_security_headers(client):
    assert app.config["DEBUG"] is False
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("Content-Security-Policy") == "default-src 'none'"
    assert resp.headers.get("X-Frame-Options") == "SAMEORIGIN"


def test_create_item_missing_or_invalid_jwt_returns_401(client):
    # Missing Authorization header
    resp = client.post("/items", json={"name": "book"})
    assert resp.status_code == 401

    # Malformed token
    resp = client.post(
        "/items",
        headers={"Authorization": "Bearer invalid.token.value"},
        json={"name": "book"},
    )
    assert resp.status_code == 401

    # Expired token
    expired_token = _make_token(sub="user-expired", exp_offset=-60)
    resp = client.post(
        "/items",
        headers={"Authorization": f"Bearer {expired_token}"},
        json={"name": "book"},
    )
    assert resp.status_code == 401

    # Token missing required exp claim
    no_exp_token = _make_token(sub="user-no-exp", include_exp=False)
    resp = client.post(
        "/items",
        headers={"Authorization": f"Bearer {no_exp_token}"},
        json={"name": "book"},
    )
    assert resp.status_code == 401


def test_create_item_invalid_input_returns_400(client):
    token = _make_token(sub="user-validation")
    headers = {"Authorization": f"Bearer {token}"}

    for payload in [{}, {"name": ""}, {"name": "   "}, {"name": "a" * 65}, {"name": 123}]:
        resp = client.post("/items", headers=headers, json=payload)
        assert resp.status_code == 400


def test_create_item_valid_token_persists_to_sqlite_returns_201(client):
    token = _make_token(sub="user-create")
    headers = {"Authorization": f"Bearer {token}"}

    resp1 = client.post("/items", headers=headers, json={"name": "book"})
    assert resp1.status_code == 201
    data1 = resp1.get_json()
    assert data1 == {"id": 1, "name": "book"}

    resp2 = client.post("/items", headers=headers, json={"name": "pen"})
    assert resp2.status_code == 201
    data2 = resp2.get_json()
    assert data2 == {"id": 2, "name": "pen"}

    db_path = _resolve_sqlite_path(app.config["DATABASE_URL"])
    with closing(sqlite3.connect(db_path)) as conn:
        rows = conn.execute("SELECT id, name, created_by FROM items ORDER BY id").fetchall()
    assert rows == [(1, "book", "user-create"), (2, "pen", "user-create")]


def test_create_item_rate_limit_exceeded_returns_429(client):
    token = _make_token(sub="user-ratelimit")
    headers = {"Authorization": f"Bearer {token}"}

    for i in range(10):
        resp = client.post("/items", headers=headers, json={"name": f"item-{i}"})
        assert resp.status_code == 201
        assert "X-RateLimit-Limit" in resp.headers
        assert "X-RateLimit-Remaining" in resp.headers

    blocked = client.post("/items", headers=headers, json={"name": "item-11"})
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers
