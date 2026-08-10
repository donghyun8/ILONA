#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(cd -- "${SCRIPT_DIR}/../.." && pwd)"
COMPOSE_FILE="${BACKEND_DIR}/compose.ec2-draft.yml"
ENV_FILE="${BACKEND_DIR}/.env"
HEALTH_TIMEOUT_SECONDS=120
POLL_INTERVAL_SECONDS=5

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || fail "Required command not found: $1"
}

env_value() {
  local name="$1"
  local line
  line="$(grep -E "^${name}=" "${ENV_FILE}" | tail -n 1 || true)"
  printf '%s' "${line#*=}" | tr -d '\r'
}

require_secret() {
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

container_health() {
  local service="$1"
  local container_id
  container_id="$("${COMPOSE[@]}" ps -q "${service}")"
  if [[ -z "${container_id}" ]]; then
    printf 'missing'
    return
  fi
  docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' \
    "${container_id}" 2>/dev/null || printf 'unknown'
}

print_log_help() {
  printf '%s\n' \
    "Inspect logs with:" \
    "docker compose -f compose.ec2-draft.yml logs --tail=200 app" \
    "docker compose -f compose.ec2-draft.yml logs --tail=200 postgis"
}

cd "${BACKEND_DIR}"

[[ -f "${COMPOSE_FILE}" ]] || fail "Missing ${COMPOSE_FILE}."
[[ -f "${BACKEND_DIR}/Dockerfile" ]] || fail "Missing backend Dockerfile."
[[ -f "${ENV_FILE}" ]] || fail "Missing ${ENV_FILE}. Copy .env.ec2.example to .env first."

require_command docker
docker compose version >/dev/null 2>&1 || fail "Docker Compose plugin is not available."
docker info >/dev/null 2>&1 || fail "Docker daemon is unavailable or permission is denied."

require_secret DB_PASSWORD
require_secret KOREA_EXPRESSWAY_API_KEY
require_secret KAKAO_MOBILITY_REST_API_KEY

COMPOSE=(docker compose --env-file "${ENV_FILE}" -f "${COMPOSE_FILE}")

printf 'Building EC2 draft images...\n'
"${COMPOSE[@]}" build

printf 'Starting app and PostGIS...\n'
"${COMPOSE[@]}" up -d
"${COMPOSE[@]}" ps

deadline=$((SECONDS + HEALTH_TIMEOUT_SECONDS))
while ((SECONDS < deadline)); do
  app_health="$(container_health app)"
  postgis_health="$(container_health postgis)"
  printf 'Health: app=%s postgis=%s\n' "${app_health}" "${postgis_health}"
  if [[ "${app_health}" == "healthy" && "${postgis_health}" == "healthy" ]]; then
    printf 'Deployment containers are healthy.\n'
    exit 0
  fi
  sleep "${POLL_INTERVAL_SECONDS}"
done

printf 'ERROR: Health check timed out after %s seconds.\n' "${HEALTH_TIMEOUT_SECONDS}" >&2
"${COMPOSE[@]}" ps >&2 || true
print_log_help >&2
exit 1
