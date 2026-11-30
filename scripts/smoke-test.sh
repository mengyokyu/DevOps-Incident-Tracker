#!/usr/bin/env bash
set -euo pipefail

project="${SMOKE_PROJECT:-pulse-smoke}"
compose=(docker compose -p "$project" -f docker-compose.yml -f docker-compose.ci.yml)

cleanup() {
    status=$?
    if [ "$status" -ne 0 ]; then
        "${compose[@]}" logs
    fi
    "${compose[@]}" down -v --remove-orphans
}
trap cleanup EXIT

request() {
    docker run --rm --network "${project}_default" curlimages/curl:8.23.0 -fsS "$@"
}

"${compose[@]}" up -d --no-build --wait

echo "Backend ready:"
request http://backend:8000/ready
echo

echo "Frontend serves the app:"
request -o /dev/null -w "%{http_code}\n" http://frontend:8080/

api=http://frontend:8080/api
json=(-H "Content-Type: application/json")
field() { sed -E "s/.*\"$1\":\"?([^,\"}]+)\"?.*/\1/"; }

echo "Everything under /api is refused without a login:"
for call in "GET $api/apps" "POST $api/apps"; do
    status=$(request -o /dev/null -w "%{http_code}" -X "${call%% *}" "${call#* }" "${json[@]}" -d '{"name": "x"}' 2>/dev/null || true)
    [ "$status" = 401 ] || { echo "$call: expected 401, got $status"; exit 1; }
done

echo "Log in as admin:"
token=$(request -X POST "$api/login" "${json[@]}" -d '{"password": "admin"}' | field token)
auth=(-H "Authorization: Bearer $token")

echo "The sample application is there:"
request "$api/apps" "${auth[@]}"
echo

echo "Create an application, a service, a team member and an incident through nginx:"
app=$(request -X POST "$api/apps" "${auth[@]}" "${json[@]}" -d '{"name": "Smoke app"}' | field id)
service=$(request -X POST "$api/apps/$app/services" "${auth[@]}" "${json[@]}" -d '{"name": "Checkout"}' | field id)
member=$(request -X POST "$api/apps/$app/members" "${auth[@]}" "${json[@]}" -d '{"name": "Dana Lee"}' | field id)
incident=$(request -X POST "$api/apps/$app/incidents" "${auth[@]}" "${json[@]}" \
    -d "{\"title\": \"Smoke test\", \"description\": \"Created by CI\", \"service_id\": $service, \"assignee_id\": $member}")
echo "$incident"
id=$(echo "$incident" | field id)

echo "Resolve it:"
request -X PATCH "$api/apps/$app/incidents/$id" "${auth[@]}" "${json[@]}" -d '{"status": "RESOLVED"}'
echo

echo "Delete the application with everything in it:"
request -o /dev/null -w "%{http_code}\n" -X DELETE "$api/apps/$app" "${auth[@]}"

echo "Smoke test passed."
