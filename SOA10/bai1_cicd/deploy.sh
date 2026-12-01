#!/usr/bin/env bash
set -euo pipefail

if [ $# -lt 1 ] || [ -z "${1:-}" ]; then
  echo "Usage: $0 <git_sha>" >&2
  exit 1
fi

GIT_SHA="$1"
IMAGE_REPO="${IMAGE_REPO:-ghcr.io/namquachnhat06/hk1_2627_int3505e_2}"
IMAGE_REPO="${IMAGE_REPO,,}"
NEW_IMAGE="${IMAGE_REPO}:${GIT_SHA}"

CONTAINER_NAME="${CONTAINER_NAME:-soa10-api}"
BACKUP_NAME="${CONTAINER_NAME}-old"
HOST_PORT="${HOST_PORT:-8000}"
READY_URL="http://localhost:${HOST_PORT}/readyz"

OLD_IMAGE=""
if docker ps -a --format '{{.Names}}' | grep -qx "$CONTAINER_NAME"; then
  OLD_IMAGE=$(docker inspect --format='{{.Config.Image}}' "$CONTAINER_NAME" 2>/dev/null || true)
fi

echo "Pulling image: $NEW_IMAGE"
docker pull "$NEW_IMAGE"

# Keep previous container for fast rollback if present
docker rm -f "$BACKUP_NAME" >/dev/null 2>&1 || true
if docker ps -a --format '{{.Names}}' | grep -qx "$CONTAINER_NAME"; then
  echo "Stopping current container ($OLD_IMAGE) and keeping backup..."
  docker stop "$CONTAINER_NAME" >/dev/null || true
  docker rename "$CONTAINER_NAME" "$BACKUP_NAME"
fi

echo "Starting new container: $NEW_IMAGE"
docker run -d \
  --name "$CONTAINER_NAME" \
  --restart unless-stopped \
  -p "${HOST_PORT}:8000" \
  "$NEW_IMAGE"

rollback() {
  echo "Readiness check failed! Rolling back..." >&2
  docker logs "$CONTAINER_NAME" >&2 || true
  docker rm -f "$CONTAINER_NAME" >/dev/null 2>&1 || true

  if docker ps -a --format '{{.Names}}' | grep -qx "$BACKUP_NAME"; then
    docker rename "$BACKUP_NAME" "$CONTAINER_NAME"
    docker start "$CONTAINER_NAME" >/dev/null
    echo "Rolled back to previous container ($OLD_IMAGE)." >&2
  elif [ -n "$OLD_IMAGE" ]; then
    docker run -d \
      --name "$CONTAINER_NAME" \
      --restart unless-stopped \
      -p "${HOST_PORT}:8000" \
      "$OLD_IMAGE" >/dev/null
    echo "Rolled back to previous image ($OLD_IMAGE)." >&2
  else
    echo "No previous container/image available to roll back to." >&2
  fi
  exit 1
}

echo "Checking readiness at $READY_URL..."
READY=false
for i in $(seq 1 15); do
  if curl -fsS "$READY_URL" >/dev/null 2>&1; then
    READY=true
    break
  fi
  sleep 1
done

if [ "$READY" != "true" ]; then
  rollback
fi

docker rm -f "$BACKUP_NAME" >/dev/null 2>&1 || true
echo "Deploy succeeded: $NEW_IMAGE is ready."
