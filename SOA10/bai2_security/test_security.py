import sqlite3
import time
import uuid
from contextlib import closing

import jwt
import pytest

from app import _resolve_sqlite_path, app, init_db, limiter


def _make_token(
    sub="1",
    exp_offset=300,
    secret=None,
    include_sub=True,
    include_exp=True,
    token_type="access",
    scopes=None,
):
    payload = {"jti": str(uuid.uuid4()), "type": token_type}
    if scopes is not None:
        payload["scopes"] = scopes
    else:
        payload["scopes"] = ["posts:read", "posts:write"]
    if include_sub:
        payload["sub"] = sub
    if include_exp:
        payload["exp"] = int(time.time()) + exp_offset
    return jwt.encode(payload, secret or app.config["JWT_SECRET"], algorithm="HS256")


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test_bai2.db"
    monkeypatch.setitem(app.config, "DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    app.config["TESTING"] = True
    limiter.reset()
    init_db()
    with app.test_client() as test_client:
        yield test_client


def test_layer1_debug_disabled_and_layer2_security_headers(client):
    assert app.config["DEBUG"] is False

    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("Content-Security-Policy") == "default-src 'none'"
    assert resp.headers.get("X-Frame-Options") == "DENY"

    # Simulated HTTPS behind reverse proxy emits HSTS
    https_resp = client.get("/healthz", headers={"X-Forwarded-Proto": "https"})
    assert "max-age=" in (https_resp.headers.get("Strict-Transport-Security") or "")

    # Sensitive auth endpoint sets Cache-Control: no-store
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "wrong"},
    )
    assert login_resp.status_code == 401
    assert "no-store" in (login_resp.headers.get("Cache-Control") or "")


def test_auth_login_refresh_logout_and_me(client):
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "AlicePass123!"},
    )
    assert resp.status_code == 200
    tokens = resp.get_json()
    assert "access_token" in tokens and "refresh_token" in tokens
    assert "no-store" in (resp.headers.get("Cache-Control") or "")

    access_headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    me_resp = client.get("/api/v1/me", headers=access_headers)
    assert me_resp.status_code == 200
    assert me_resp.get_json()["email"] == "alice@example.com"
    assert "no-store" in (me_resp.headers.get("Cache-Control") or "")

    # Refresh token creates a new access token
    refresh_resp = client.post(
        "/api/v1/auth/refresh",
        headers={"Authorization": f"Bearer {tokens['refresh_token']}"},
    )
    assert refresh_resp.status_code == 200
    assert "access_token" in refresh_resp.get_json()

    # Logout revokes current access token JTI
    logout_resp = client.post("/api/v1/auth/logout", headers=access_headers)
    assert logout_resp.status_code == 200
    revoked_resp = client.get("/api/v1/me", headers=access_headers)
    assert revoked_resp.status_code == 401


def test_posts_crud_bola_and_input_validation(client):
    login_alice = client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "AlicePass123!"},
    ).get_json()
    headers = {"Authorization": f"Bearer {login_alice['access_token']}"}

    # Missing/invalid JWT -> 401
    assert client.get("/api/v1/posts").status_code == 401
    assert (
        client.get(
            "/api/v1/posts",
            headers={"Authorization": "Bearer bad.jwt.token"},
        ).status_code
        == 401
    )

    # BOLA: Alice cannot read Bob's private post (id=2)
    bola_resp = client.get("/api/v1/posts/2", headers=headers)
    assert bola_resp.status_code == 403

    # Input validation: mass assignment / invalid type -> 400
    bad_post = client.post(
        "/api/v1/posts",
        headers=headers,
        json={"content": "hello", "author_id": 999},
    )
    assert bad_post.status_code == 400

    empty_post = client.post("/api/v1/posts", headers=headers, json={"content": "   "})
    assert empty_post.status_code == 400

    # Create, update, delete own post
    created = client.post(
        "/api/v1/posts",
        headers=headers,
        json={"content": "Alice new secure post", "is_private": False},
    )
    assert created.status_code == 201
    post_id = created.get_json()["id"]

    updated = client.patch(
        f"/api/v1/posts/{post_id}",
        headers=headers,
        json={"content": "Alice updated post"},
    )
    assert updated.status_code == 200
    assert updated.get_json()["content"] == "Alice updated post"

    deleted = client.delete(f"/api/v1/posts/{post_id}", headers=headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/v1/posts/{post_id}", headers=headers).status_code == 404


def test_practice_54_items_jwt_validation_sqlite_and_rate_limit(client):
    # Invalid / expired JWT -> 401
    assert client.post("/items", json={"name": "book"}).status_code == 401
    expired = _make_token(sub="user-expired", exp_offset=-60)
    assert (
        client.post(
            "/items",
            headers={"Authorization": f"Bearer {expired}"},
            json={"name": "book"},
        ).status_code
        == 401
    )

    val_token = _make_token(sub="user-validation")
    val_headers = {"Authorization": f"Bearer {val_token}"}

    # Input validation -> 400
    for payload in [{}, {"name": ""}, {"name": "   "}, {"name": "a" * 65}, {"name": 123}, {"name": "ok", "extra": 1}]:
        assert client.post("/items", headers=val_headers, json=payload).status_code == 400

    token = _make_token(sub="user-54")
    headers = {"Authorization": f"Bearer {token}"}

    # Valid requests + rate limit (10/minute)
    for i in range(10):
        resp = client.post("/items", headers=headers, json={"name": f"book-{i}"})
        assert resp.status_code == 201
        assert "X-RateLimit-Limit" in resp.headers
        assert "X-RateLimit-Remaining" in resp.headers

    blocked = client.post("/items", headers=headers, json={"name": "book-11"})
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers

    db_path = _resolve_sqlite_path(app.config["DATABASE_URL"])
    with closing(sqlite3.connect(db_path)) as conn:
        rows = conn.execute("SELECT name, created_by FROM items ORDER BY id").fetchall()
    assert len(rows) == 10
    assert rows[0] == ("book-0", "user-54")
