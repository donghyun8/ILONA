#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
COMPOSE_FILE="${BACKEND_DIR}/compose.ec2-draft.yml"
ENV_FILE="${BACKEND_DIR}/.env"
HEALTH_TIMEOUT_SECONDS=90
POLL_INTERVAL_SECONDS=3

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

env_value() {
  local name="$1"
  local line
  line="$(grep -E "^${name}=" "${ENV_FILE}" | tail -n 1 || true)"
  printf '%s' "${line#*=}" | tr -d '\r'
}

require_configured() {
  local name="$1"
  local value
  value="$(env_value "${name}")"
  case "${value}" in
    ""|\"\"|"''"|CHANGE_ME*)
      fail "${name} must be configured in ${ENV_FILE}."
      ;;
  esac
  printf '%s: configured\n' "${name}"
}

cd "${BACKEND_DIR}"

command -v docker >/dev/null 2>&1 || fail "Required command not found: docker"
docker compose version >/dev/null 2>&1 || fail "Docker Compose plugin is not available."
[[ -f "${ENV_FILE}" ]] || fail "Missing ${ENV_FILE}."

require_configured DB_PASSWORD
require_configured KOREA_EXPRESSWAY_API_KEY

COMPOSE=(docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}")
DB_NAME="$(env_value DB_NAME)"
DB_USER="$(env_value DB_USER)"
DB_NAME="${DB_NAME:-restplace}"
DB_USER="${DB_USER:-restplace}"

printf 'Ensuring PostGIS is running...\n'
"${COMPOSE[@]}" up -d postgis

deadline=$((SECONDS + HEALTH_TIMEOUT_SECONDS))
while ((SECONDS < deadline)); do
  postgis_id="$("${COMPOSE[@]}" ps -q postgis)"
  if [[ -n "${postgis_id}" ]]; then
    postgis_health="$(docker inspect --format '{{.State.Health.Status}}' "${postgis_id}" 2>/dev/null || true)"
    if [[ "${postgis_health}" == "healthy" ]]; then
      break
    fi
  fi
  sleep "${POLL_INTERVAL_SECONDS}"
done

[[ "${postgis_health:-}" == "healthy" ]] \
  || fail "PostGIS did not become healthy within ${HEALTH_TIMEOUT_SECONDS} seconds."

printf 'Running explicit Korea Expressway one-shot synchronization...\n'
if ! "${COMPOSE[@]}" run --rm place-sync; then
  printf '%s\n' \
    "Synchronization failed. Inspect the one-shot output above and run:" \
    "docker compose -f compose.ec2-draft.yml logs --tail=200 postgis" >&2
  exit 1
fi

rest_area_count="$("${COMPOSE[@]}" exec -T postgis \
  psql -X -v ON_ERROR_STOP=1 \
  -U "${DB_USER}" \
  -d "${DB_NAME}" \
  -tAc "SELECT count(*) FROM places WHERE source = 'KOREA_EXPRESSWAY' AND category = 'REST_AREA';")"
rest_area_count="$(printf '%s' "${rest_area_count}" | tr -d '[:space:]')"

[[ "${rest_area_count}" =~ ^[0-9]+$ ]] \
  || fail "Could not read the synchronized REST_AREA count."
((rest_area_count > 0)) \
  || fail "Synchronization completed but no KOREA_EXPRESSWAY REST_AREA rows were found."

printf 'KOREA_EXPRESSWAY REST_AREA rows: %s\n' "${rest_area_count}"
printf 'Place synchronization completed successfully.\n'
