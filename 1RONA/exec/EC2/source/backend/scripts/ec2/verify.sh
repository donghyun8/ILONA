#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
COMPOSE_FILE="${BACKEND_DIR}/compose.ec2-draft.yml"
ENV_FILE="${BACKEND_DIR}/.env"

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

env_value_or_default() {
  local name="$1"
  local default_value="$2"
  local line
  local value
  line="$(grep -E "^${name}=" "${ENV_FILE}" | tail -n 1 || true)"
  value="$(printf '%s' "${line#*=}" | tr -d '\r')"
  printf '%s' "${value:-${default_value}}"
}

container_health() {
  local service="$1"
  local container_id
  container_id="$("${COMPOSE[@]}" ps -q "${service}")"
  [[ -n "${container_id}" ]] || fail "${service} container is not running."
  docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' \
    "${container_id}"
}

cd "${BACKEND_DIR}"

command -v docker >/dev/null 2>&1 || fail "Required command not found: docker"
command -v curl >/dev/null 2>&1 || fail "Required command not found: curl"
docker compose version >/dev/null 2>&1 || fail "Docker Compose plugin is not available."
[[ -f "${ENV_FILE}" ]] || fail "Missing ${ENV_FILE}."

COMPOSE=(docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}")
APP_PORT="$(env_value_or_default APP_PORT 8080)"

"${COMPOSE[@]}" ps

app_health="$(container_health app)"
postgis_health="$(container_health postgis)"
[[ "${app_health}" == "healthy" ]] || fail "app health is ${app_health}, expected healthy."
[[ "${postgis_health}" == "healthy" ]] || fail "postgis health is ${postgis_health}, expected healthy."
printf 'Container health: app=healthy postgis=healthy\n'

health_body="$(curl --fail --silent --show-error --max-time 10 \
  "http://127.0.0.1:${APP_PORT}/actuator/health")"
printf '%s' "${health_body}" \
  | grep -Eq '"status"[[:space:]]*:[[:space:]]*"UP"' \
  || fail "Actuator health status is not UP."
printf '%s' "${health_body}" \
  | grep -Eq '"db"[[:space:]]*:[[:space:]]*\{[^}]*"status"[[:space:]]*:[[:space:]]*"UP"' \
  || fail "Actuator DB component status is not UP."
printf 'Actuator health: status=UP db=UP\n'

response_file="$(mktemp)"
trap 'rm -f "${response_file}"' EXIT
http_status="$(curl --silent --show-error --max-time 10 \
  --output "${response_file}" \
  --write-out '%{http_code}' \
  "http://127.0.0.1:${APP_PORT}/api/v1/driving/recommendations")"
[[ "${http_status}" == "200" ]] \
  || fail "Recommendation endpoint returned HTTP ${http_status}, expected 200."
grep -Eq '"recommendations"[[:space:]]*:[[:space:]]*\[' "${response_file}" \
  || fail "Recommendation response does not contain recommendations."

if grep -Eq '"status"[[:space:]]*:[[:space:]]*"NO_LOCATION"' "${response_file}"; then
  grep -Eq '"recommendations"[[:space:]]*:[[:space:]]*\[[[:space:]]*\]' "${response_file}" \
    || fail "NO_LOCATION response must contain an empty recommendations array."
  printf 'Recommendation endpoint: HTTP 200, status=NO_LOCATION, recommendations=[]\n'
else
  printf 'Recommendation endpoint: HTTP 200 with a valid recommendations field.\n'
fi
