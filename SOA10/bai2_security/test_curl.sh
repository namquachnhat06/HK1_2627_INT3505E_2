#!/usr/bin/env bash
set -euo pipefail

PORT="${1:-8050}"
BASE_URL="${2:-http://127.0.0.1:${PORT}}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
EVIDENCE_FILE="${3:-$SCRIPT_DIR/curl_evidence.txt}"

VENV_PY="$SCRIPT_DIR/../.venv/bin/python"
if [ -x "$VENV_PY" ]; then
  PYTHON_BIN="$VENV_PY"
else
  PYTHON_BIN="python3"
fi

TMP_DB="/tmp/bai2_curl_demo_${PORT}.db"
rm -f "$TMP_DB"

export PORT="$PORT"
export JWT_SECRET="${JWT_SECRET:-local-demo-secret-key-at-least-32-bytes}"
export DATABASE_URL="sqlite:///$TMP_DB"
export REDIS_URL="memory://"
export FORCE_HTTPS="false"

SERVER_PID=""
cleanup() {
  if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
    kill "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
  rm -f "$TMP_DB"
}
trap cleanup EXIT

"$PYTHON_BIN" "$SCRIPT_DIR/app.py" >/tmp/bai2_curl_server_"${PORT}".log 2>&1 &
SERVER_PID=$!

READY=false
for _ in $(seq 1 40); do
  if curl -sS "$BASE_URL/healthz" 2>/dev/null | grep -q '"ok"'; then
    READY=true
    break
  fi
  sleep 0.25
done

if [ "$READY" != "true" ]; then
  echo "Temporary server failed to start on $BASE_URL" >&2
  cat /tmp/bai2_curl_server_"${PORT}".log >&2 || true
  exit 1
fi

{
  echo "========================================================================"
  echo "1. Missing JWT -> 401 Unauthorized + Security Headers"
  echo "========================================================================"
  curl -sS -i "$BASE_URL/api/v1/posts"
  echo ""

  echo "========================================================================"
  echo "2. Invalid JWT -> 401 Unauthorized"
  echo "========================================================================"
  curl -sS -i -H "Authorization: Bearer invalid.token.here" "$BASE_URL/api/v1/posts"
  echo ""

  echo "========================================================================"
  echo "3. Valid Login (POST /api/v1/auth/login) -> 200 OK + Cache-Control: no-store"
  echo "========================================================================"
  LOGIN_RESP=$(curl -sS -i -X POST "$BASE_URL/api/v1/auth/login" \
    -H "Content-Type: application/json" \
    -d '{"email":"alice@example.com","password":"AlicePass123!"}')
  printf '%s\n\n' "$LOGIN_RESP"

  ACCESS_TOKEN=$(printf '%s' "$LOGIN_RESP" | tr -d '\r' | awk 'BEGIN{RS="\n\n"} NR==2' | "$PYTHON_BIN" -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

  echo "========================================================================"
  echo "4. Authenticated /api/v1/me (X-Forwarded-Proto: https) -> 200 OK + HSTS + no-store"
  echo "========================================================================"
  curl -sS -i -H "Authorization: Bearer $ACCESS_TOKEN" -H "X-Forwarded-Proto: https" "$BASE_URL/api/v1/me"
  echo ""

  echo "========================================================================"
  echo "5. BOLA Protection (Alice GET /api/v1/posts/2) -> 403 Forbidden"
  echo "========================================================================"
  curl -sS -i -H "Authorization: Bearer $ACCESS_TOKEN" "$BASE_URL/api/v1/posts/2"
  echo ""

  echo "========================================================================"
  echo "6. Input Validation / Mass Assignment Rejected -> 400 Bad Request"
  echo "========================================================================"
  curl -sS -i -X POST "$BASE_URL/api/v1/posts" \
    -H "Authorization: Bearer $ACCESS_TOKEN" \
    -H "Content-Type: application/json" \
    -d '{"content":"hack","author_id":999}'
  echo ""

  echo "========================================================================"
  echo "7. Valid CRUD Create Post -> 201 Created"
  echo "========================================================================"
  curl -sS -i -X POST "$BASE_URL/api/v1/posts" \
    -H "Authorization: Bearer $ACCESS_TOKEN" \
    -H "Content-Type: application/json" \
    -d '{"content":"Hello secure SOA10 world","is_private":false}'
  echo ""

  echo "========================================================================"
  echo "8. Rate Limiting (POST /items, 10/minute -> 11th returns 429 Too Many Requests)"
  echo "========================================================================"
  for i in $(seq 1 11); do
    echo "--- Request #$i ---"
    curl -sS -i -X POST "$BASE_URL/items" \
      -H "Authorization: Bearer $ACCESS_TOKEN" \
      -H "Content-Type: application/json" \
      -d '{"name":"book"}'
    echo ""
  done
} | tee "$EVIDENCE_FILE"
