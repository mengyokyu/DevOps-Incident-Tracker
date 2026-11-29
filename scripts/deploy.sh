#!/usr/bin/env bash
# Runs on the VM. Pulls the given image tag, restarts the stack, and rolls back
# to the previously deployed tag if the app does not come up healthy.
#   IMAGE_TAG=<sha> GHCR_OWNER=<owner> ./scripts/deploy.sh
set -euo pipefail

cd "$(dirname "$0")/.."
: "${IMAGE_TAG:?IMAGE_TAG is required}" "${GHCR_OWNER:?GHCR_OWNER is required}"
export IMAGE_TAG GHCR_OWNER

compose=(docker compose -f docker-compose.prod.yml)
previous=$(cat .deployed_tag 2>/dev/null || true)

# Asks the backend, through the frontend's nginx, the same way users reach it.
healthy() {
    for _ in $(seq 1 30); do
        if "${compose[@]}" exec -T frontend wget -q -O /dev/null http://127.0.0.1:8080/api/dashboard; then
            return 0
        fi
        sleep 5
    done
    return 1
}

echo "Deploying $IMAGE_TAG (previous: ${previous:-none})"
"${compose[@]}" pull
"${compose[@]}" up -d --remove-orphans

if healthy; then
    echo "$IMAGE_TAG" > .deployed_tag
    docker image prune -f > /dev/null
    echo "Deployed $IMAGE_TAG"
    exit 0
fi

echo "Health check failed." >&2
"${compose[@]}" logs --tail 50 backend frontend >&2
if [ -n "$previous" ]; then
    echo "Rolling back to $previous" >&2
    IMAGE_TAG="$previous" "${compose[@]}" up -d --remove-orphans
fi
exit 1
