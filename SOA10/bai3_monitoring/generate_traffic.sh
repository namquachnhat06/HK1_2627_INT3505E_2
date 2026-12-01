#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${1:-http://127.0.0.1:8000}"
ROUNDS="${2:-20}"

echo "Sending sample traffic ($ROUNDS rounds) to $BASE_URL..."
for i in $(seq 1 "$ROUNDS"); do
  curl -s -o /dev/null "$BASE_URL/health"
  curl -s -o /dev/null "$BASE_URL/orders"
  curl -s -o /dev/null -X POST "$BASE_URL/orders"
  curl -s -o /dev/null -X POST "$BASE_URL/orders?delay=0.08"

  if [ $((i % 4)) -eq 0 ]; then
    curl -s -o /dev/null "$BASE_URL/api/slow?delay=0.45"
  fi
  if [ $((i % 5)) -eq 0 ]; then
    curl -s -o /dev/null "$BASE_URL/api/error"
  fi
  sleep 0.3
done
echo "Traffic generation completed."
