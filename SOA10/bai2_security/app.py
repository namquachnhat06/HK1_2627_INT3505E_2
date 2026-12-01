import os
import re
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

import jwt
from flask import Flask, g, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_talisman import Talisman
from werkzeug.security import check_password_hash, generate_password_hash


def _load_local_dotenv() -> None:
    """Load key=value pairs from a local .env file without overriding existing env vars."""
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_local_dotenv()


def _require_jwt_secret() -> str:
    secret = os.environ.get("JWT_SECRET", "").strip()
    if len(secret) < 16:
        raise RuntimeError(
            "JWT_SECRET environment variable must be set (at least 16 characters)."
        )
    return secret


# (1) Secrets & Config from environment (no hardcoded secrets, DEBUG=False)
JWT_SECRET = _require_jwt_secret()
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///bai2_security.db")
REDIS_URL = os.environ.get("REDIS_URL", "memory://")
FORCE_HTTPS = os.environ.get("FORCE_HTTPS", "false").lower() in ("1", "true", "yes")
ACCESS_TTL_SECONDS = int(os.environ.get("ACCESS_TTL_SECONDS", "900"))
REFRESH_TTL_SECONDS = int(os.environ.get("REFRESH_TTL_SECONDS", "604800"))

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SENSITIVE_PATH_PREFIXES = ("/api/v1/auth/", "/api/v1/me")

app = Flask(__name__)
app.config["DEBUG"] = False
app.config["JWT_SECRET"] = JWT_SECRET
app.config["DATABASE_URL"] = DATABASE_URL

# (2) Security Headers via Flask-Talisman
Talisman(
    app,
    force_https=FORCE_HTTPS,
    strict_transport_security=True,
    frame_options="DENY",
    content_security_policy={"default-src": "'none'"},
)


@app.after_request
def apply_sensitive_headers(resp):
    """Disable caching on auth/identity responses."""
    if request.path.startswith(SENSITIVE_PATH_PREFIXES):
        resp.cache_control.no_store = True
    return resp


def _resolve_sqlite_path(db_url: str) -> str:
    """Resolve a SQLite URL or filesystem path to a sqlite3 target string."""
    if db_url == "sqlite:///:memory:":
        return ":memory:"
    if db_url.startswith("sqlite:////"):
        return "/" + db_url[len("sqlite:////") :]
    if db_url.startswith("sqlite:///"):
        return db_url[len("sqlite:///") :]
    return db_url


def _get_db_connection() -> sqlite3.Connection:
    """Open a SQLite connection using the configured DATABASE_URL."""
    db_path = _resolve_sqlite_path(app.config["DATABASE_URL"])
    if db_path != ":memory:":
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Initialize SQLite schema and seed demo users/posts if empty."""
    with closing(_get_db_connection()) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                scopes TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                author_id INTEGER NOT NULL,
                content TEXT NOT NULL,
                is_private INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (author_id) REFERENCES users (id)
            );

            CREATE TABLE IF NOT EXISTS revoked_tokens (
                jti TEXT PRIMARY KEY,
                revoked_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                created_by TEXT
            );
            """
        )

        existing_users = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()["cnt"]
        if existing_users == 0:
            conn.execute(
                "INSERT INTO users (email, password_hash, scopes) VALUES (?, ?, ?)",
                (
                    "alice@example.com",
                    generate_password_hash("AlicePass123!", method="pbkdf2:sha256"),
                    "posts:read posts:write",
                ),
            )
            conn.execute(
                "INSERT INTO users (email, password_hash, scopes) VALUES (?, ?, ?)",
                (
                    "bob@example.com",
                    generate_password_hash("BobPass123!", method="pbkdf2:sha256"),
                    "posts:read posts:write",
                ),
            )
            alice_id = conn.execute(
                "SELECT id FROM users WHERE email = ?", ("alice@example.com",)
            ).fetchone()["id"]
            bob_id = conn.execute(
                "SELECT id FROM users WHERE email = ?", ("bob@example.com",)
            ).fetchone()["id"]
            now_iso = datetime.now(timezone.utc).isoformat()
            conn.execute(
                "INSERT INTO posts (author_id, content, is_private, created_at) VALUES (?, ?, ?, ?)",
                (alice_id, "Public welcome post by Alice", 0, now_iso),
            )
            conn.execute(
                "INSERT INTO posts (author_id, content, is_private, created_at) VALUES (?, ?, ?, ?)",
                (bob_id, "Bob private draft post", 1, now_iso),
            )

        conn.commit()


def _decode_jwt(token: str, expected_type: str | None = None) -> dict:
    """Decode and validate JWT signature, expiry, subject, and optional token type."""
    claims = jwt.decode(
        token,
        app.config["JWT_SECRET"],
        algorithms=["HS256"],
        options={"require": ["sub", "exp", "jti", "type"]},
    )
    if expected_type and claims.get("type") != expected_type:
        raise jwt.InvalidTokenError("unexpected token type")
    return claims


def _is_token_revoked(jti: str) -> bool:
    with closing(_get_db_connection()) as conn:
        row = conn.execute(
            "SELECT 1 FROM revoked_tokens WHERE jti = ?", (jti,)
        ).fetchone()
        return row is not None


def _issue_token(user_row: sqlite3.Row, token_type: str, ttl_seconds: int) -> str:
    now = int(time.time())
    payload = {
        "sub": str(user_row["id"]),
        "scopes": user_row["scopes"].split(),
        "type": token_type,
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + ttl_seconds,
    }
    return jwt.encode(payload, app.config["JWT_SECRET"], algorithm="HS256")


# (3) Rate Limiting via Flask-Limiter (verified JWT user_id or client IP)
def client_key() -> str:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
        try:
            claims = jwt.decode(
                token,
                app.config["JWT_SECRET"],
                algorithms=["HS256"],
                options={"require": ["sub", "exp"]},
            )
            return "u:" + str(claims["sub"])
        except (jwt.PyJWTError, KeyError):
            pass
    return "ip:" + get_remote_address()


limiter = Limiter(
    key_func=client_key,
    app=app,
    storage_uri=REDIS_URL,
    default_limits=["200/hour", "60/minute"],
    headers_enabled=True,
)


@app.errorhandler(429)
def too_many_requests(e):
    return jsonify(error="rate_limit_exceeded", message="too many requests"), 429


def jwt_required(required_scope: str | None = None, token_type: str = "access"):
    """Decorator enforcing valid, non-revoked JWT and optional scope."""

    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            auth_header = request.headers.get("Authorization", "")
            if not auth_header.startswith("Bearer "):
                return jsonify(error="unauthorized", message="missing token"), 401
            token = auth_header[7:]
            try:
                claims = _decode_jwt(token, expected_type=token_type)
            except jwt.PyJWTError:
                return jsonify(error="unauthorized", message="invalid token"), 401

            if _is_token_revoked(str(claims["jti"])):
                return jsonify(error="unauthorized", message="token revoked"), 401

            if required_scope and required_scope not in claims.get("scopes", []):
                return jsonify(error="forbidden", message="insufficient scope"), 403

            g.user = claims
            return f(*args, **kwargs)

        return wrapper

    return decorator


def _require_json_dict(allowed_keys: set[str]) -> tuple[dict | None, tuple | None]:
    """Validate JSON body is a dict and contains only allowed keys."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return None, (jsonify(error="validation_error", message="JSON object required"), 400)
    extra_keys = set(body.keys()) - allowed_keys
    if extra_keys:
        return None, (
            jsonify(
                error="validation_error",
                message=f"unexpected fields: {', '.join(sorted(extra_keys))}",
            ),
            400,
        )
    return body, None


@app.get("/healthz")
@limiter.exempt
def healthz():
    return jsonify(status="ok"), 200


@app.get("/readyz")
@limiter.exempt
def readyz():
    with closing(_get_db_connection()) as conn:
        conn.execute("SELECT 1")
    return jsonify(status="ready"), 200


# --- Auth endpoints (SOA6 OpenAPI + SecurityAudit) ---
@app.post("/api/v1/auth/login")
@limiter.limit("5/minute;20/hour", key_func=get_remote_address)
def login():
    body, err_resp = _require_json_dict({"email", "password"})
    if err_resp:
        return err_resp

    email = body.get("email")
    password = body.get("password")
    if (
        not isinstance(email, str)
        or not isinstance(password, str)
        or not (3 <= len(email) <= 120)
        or not (1 <= len(password) <= 128)
        or not EMAIL_RE.match(email.strip())
    ):
        return jsonify(error="validation_error", message="invalid email or password format"), 400

    normalized_email = email.strip().lower()
    with closing(_get_db_connection()) as conn:
        user = conn.execute(
            "SELECT id, email, password_hash, scopes FROM users WHERE email = ?",
            (normalized_email,),
        ).fetchone()

    if user is None or not check_password_hash(user["password_hash"], password):
        return jsonify(error="invalid_credentials", message="Invalid email or password"), 401

    return (
        jsonify(
            access_token=_issue_token(user, "access", ACCESS_TTL_SECONDS),
            refresh_token=_issue_token(user, "refresh", REFRESH_TTL_SECONDS),
        ),
        200,
    )


@app.post("/api/v1/auth/refresh")
@jwt_required(token_type="refresh")
def refresh_token():
    user_id = int(g.user["sub"])
    with closing(_get_db_connection()) as conn:
        user = conn.execute(
            "SELECT id, email, scopes FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if user is None:
        return jsonify(error="unauthorized", message="user not found"), 401
    return jsonify(access_token=_issue_token(user, "access", ACCESS_TTL_SECONDS)), 200


@app.post("/api/v1/auth/logout")
@jwt_required(token_type="access")
def logout():
    jti = str(g.user["jti"])
    with closing(_get_db_connection()) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO revoked_tokens (jti, revoked_at) VALUES (?, ?)",
            (jti, int(time.time())),
        )
        conn.commit()
    return jsonify(status="logged_out"), 200


@app.get("/api/v1/me")
@jwt_required(token_type="access")
def me():
    user_id = int(g.user["sub"])
    with closing(_get_db_connection()) as conn:
        user = conn.execute(
            "SELECT id, email, scopes FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if user is None:
        return jsonify(error="not_found", message="user not found"), 404
    return (
        jsonify(
            id=user["id"],
            email=user["email"],
            scopes=user["scopes"].split(),
        ),
        200,
    )


# --- Posts CRUD endpoints (SOA6 OpenAPI + BOLA protection + input validation) ---
def _serialize_post(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "author_id": row["author_id"],
        "content": row["content"],
        "is_private": bool(row["is_private"]),
        "created_at": row["created_at"],
    }


@app.get("/api/v1/posts")
@jwt_required(required_scope="posts:read")
def list_posts():
    user_id = int(g.user["sub"])
    with closing(_get_db_connection()) as conn:
        rows = conn.execute(
            """
            SELECT id, author_id, content, is_private, created_at
            FROM posts
            WHERE is_private = 0 OR author_id = ?
            ORDER BY id ASC
            """,
            (user_id,),
        ).fetchall()
    return jsonify([_serialize_post(r) for r in rows]), 200


@app.get("/api/v1/posts/<int:post_id>")
@jwt_required(required_scope="posts:read")
def get_post(post_id: int):
    user_id = int(g.user["sub"])
    with closing(_get_db_connection()) as conn:
        row = conn.execute(
            "SELECT id, author_id, content, is_private, created_at FROM posts WHERE id = ?",
            (post_id,),
        ).fetchone()
    if row is None:
        return jsonify(error="not_found", message="Post not found"), 404
    if row["is_private"] and row["author_id"] != user_id:
        return jsonify(error="forbidden", message="Access denied to private post"), 403
    return jsonify(_serialize_post(row)), 200


@app.post("/api/v1/posts")
@limiter.limit("10/minute")
@jwt_required(required_scope="posts:write")
def create_post():
    body, err_resp = _require_json_dict({"content", "is_private"})
    if err_resp:
        return err_resp

    content = body.get("content")
    is_private = body.get("is_private", False)
    if not isinstance(content, str) or not content.strip() or not (1 <= len(content.strip()) <= 500):
        return jsonify(error="validation_error", message="content must be 1..500 characters"), 400
    if not isinstance(is_private, bool):
        return jsonify(error="validation_error", message="is_private must be a boolean"), 400

    author_id = int(g.user["sub"])
    created_at = datetime.now(timezone.utc).isoformat()
    cleaned_content = content.strip()
    with closing(_get_db_connection()) as conn:
        cursor = conn.execute(
            "INSERT INTO posts (author_id, content, is_private, created_at) VALUES (?, ?, ?, ?)",
            (author_id, cleaned_content, 1 if is_private else 0, created_at),
        )
        conn.commit()
        post_id = cursor.lastrowid
        row = conn.execute(
            "SELECT id, author_id, content, is_private, created_at FROM posts WHERE id = ?",
            (post_id,),
        ).fetchone()
    return jsonify(_serialize_post(row)), 201


@app.patch("/api/v1/posts/<int:post_id>")
@limiter.limit("10/minute")
@jwt_required(required_scope="posts:write")
def update_post(post_id: int):
    body, err_resp = _require_json_dict({"content", "is_private"})
    if err_resp:
        return err_resp
    if not body:
        return jsonify(error="validation_error", message="at least one field required"), 400

    user_id = int(g.user["sub"])
    with closing(_get_db_connection()) as conn:
        row = conn.execute(
            "SELECT id, author_id, content, is_private, created_at FROM posts WHERE id = ?",
            (post_id,),
        ).fetchone()
        if row is None:
            return jsonify(error="not_found", message="Post not found"), 404
        if row["author_id"] != user_id:
            return jsonify(error="forbidden", message="Only the author can modify this post"), 403

        new_content = row["content"]
        new_private = row["is_private"]
        if "content" in body:
            c = body["content"]
            if not isinstance(c, str) or not c.strip() or not (1 <= len(c.strip()) <= 500):
                return jsonify(error="validation_error", message="content must be 1..500 characters"), 400
            new_content = c.strip()
        if "is_private" in body:
            p = body["is_private"]
            if not isinstance(p, bool):
                return jsonify(error="validation_error", message="is_private must be a boolean"), 400
            new_private = 1 if p else 0

        conn.execute(
            "UPDATE posts SET content = ?, is_private = ? WHERE id = ?",
            (new_content, new_private, post_id),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT id, author_id, content, is_private, created_at FROM posts WHERE id = ?",
            (post_id,),
        ).fetchone()
    return jsonify(_serialize_post(updated)), 200


@app.delete("/api/v1/posts/<int:post_id>")
@limiter.limit("10/minute")
@jwt_required(required_scope="posts:write")
def delete_post(post_id: int):
    user_id = int(g.user["sub"])
    with closing(_get_db_connection()) as conn:
        row = conn.execute(
            "SELECT id, author_id FROM posts WHERE id = ?",
            (post_id,),
        ).fetchone()
        if row is None:
            return jsonify(error="not_found", message="Post not found"), 404
        if row["author_id"] != user_id:
            return jsonify(error="forbidden", message="Only the author can delete this post"), 403
        conn.execute("DELETE FROM posts WHERE id = ?", (post_id,))
        conn.commit()
    return "", 204


# --- Practice 5.4 endpoint preserved ---
@app.post("/items")
@limiter.limit("10/minute")
@jwt_required()
def create_item():
    """Practice 5.4 endpoint: JWT auth, rate-limit, validation, parameterized SQL."""
    body, err_resp = _require_json_dict({"name"})
    if err_resp:
        return err_resp
    name = body.get("name")
    if not isinstance(name, str) or not name.strip() or not 1 <= len(name.strip()) <= 64:
        return jsonify(err="invalid name"), 400

    cleaned_name = name.strip()
    subject = str(g.user["sub"])
    with closing(_get_db_connection()) as conn:
        cursor = conn.execute(
            "INSERT INTO items (name, created_by) VALUES (?, ?)",
            (cleaned_name, subject),
        )
        conn.commit()
        item_id = cursor.lastrowid
    return jsonify(id=item_id, name=cleaned_name), 201


@app.get("/items")
@jwt_required()
def list_items():
    subject = str(g.user["sub"])
    with closing(_get_db_connection()) as conn:
        rows = conn.execute(
            "SELECT id, name FROM items WHERE created_by = ? ORDER BY id ASC",
            (subject,),
        ).fetchall()
    return jsonify([{"id": r["id"], "name": r["name"]} for r in rows]), 200


init_db()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "8000")))
