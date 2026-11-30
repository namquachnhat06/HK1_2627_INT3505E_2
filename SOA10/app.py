import os
import sqlite3
import time
from contextlib import closing
from functools import wraps
from pathlib import Path

import jwt
from flask import Flask, g, jsonify, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_talisman import Talisman
from prometheus_flask_exporter import PrometheusMetrics

app = Flask(__name__)

# (1) Secrets & configuration from environment (safe fallbacks for local tests)
JWT_SECRET = os.environ.get("JWT_SECRET", "dev-secret-change-in-production-32bytes")
DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///soa10.db")
REDIS_URL = os.environ.get("REDIS_URL", "memory://")
FORCE_HTTPS = os.environ.get("FORCE_HTTPS", "false").lower() in ("1", "true", "yes")

app.config["DEBUG"] = False
app.config["JWT_SECRET"] = JWT_SECRET
app.config["DATABASE_URL"] = DATABASE_URL

# (2) Security headers
Talisman(
    app,
    force_https=FORCE_HTTPS,
    strict_transport_security=True,
    content_security_policy={"default-src": "'none'"},
)

# (5) Prometheus RED metrics (/metrics)
metrics = PrometheusMetrics(app)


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
    return sqlite3.connect(db_path, timeout=10.0)


def init_db() -> None:
    """Initialize SQLite schema if it does not exist yet."""
    with closing(_get_db_connection()) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                created_by TEXT
            )
            """
        )
        conn.commit()


# (3) Rate-limiting: verified JWT sub or fallback to client IP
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
    headers_enabled=True,
)


@app.errorhandler(429)
def too_many_requests(e):
    return jsonify(err="too many requests"), 429


# (4) JWT authentication decorator
def jwt_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return jsonify(err="missing token"), 401
        token = auth_header[7:]
        try:
            g.user = jwt.decode(
                token,
                app.config["JWT_SECRET"],
                algorithms=["HS256"],
                options={"require": ["sub", "exp"]},
            )
        except jwt.PyJWTError:
            return jsonify(err="invalid token"), 401
        return f(*args, **kwargs)

    return wrapper


@app.get("/healthz")
@limiter.exempt
def healthz():
    """Liveness probe endpoint."""
    return jsonify(status="ok"), 200


@app.get("/readyz")
@limiter.exempt
def readyz():
    """Readiness probe endpoint."""
    with closing(_get_db_connection()) as conn:
        conn.execute("SELECT 1")
    return jsonify(status="ready"), 200


@app.post("/items")
@limiter.limit("10/minute")
@jwt_required
def create_item():
    """Create an item after rate-limit, JWT auth, and payload validation."""
    body = request.get_json(silent=True)
    name = body.get("name") if isinstance(body, dict) else None
    if not isinstance(name, str) or not name.strip() or not 1 <= len(name) <= 64:
        return jsonify(err="invalid name"), 400

    init_db()
    subject = str(g.user["sub"])
    with closing(_get_db_connection()) as conn:
        cursor = conn.execute(
            "INSERT INTO items (name, created_by) VALUES (?, ?)",
            (name, subject),
        )
        conn.commit()
        item_id = cursor.lastrowid

    return jsonify(id=item_id, name=name), 201


@app.post("/orders")
def create_order():
    """Sample endpoint for RED metrics and optional latency simulation."""
    raw_delay = request.args.get("delay")
    if raw_delay is not None:
        try:
            delay = float(raw_delay)
        except ValueError:
            return jsonify(err="invalid delay"), 400
        if not 0 <= delay <= 10:
            return jsonify(err="delay out of range"), 400
        if delay > 0:
            time.sleep(delay)
    return jsonify(id=42), 201


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)
