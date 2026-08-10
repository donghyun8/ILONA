#!/usr/bin/env bash
# 주행 시뮬레이터 + 추천 API 스모크 테스트 (Termux / 일반 리눅스 공용).
#
# GPS 버퍼는 15초만 보관하고 유효 좌표 5개와 관찰 시간 4초를 모두 채워야 READY가 되므로
# 좌표를 실시간 간격으로 연속 전송한 직후에 상태·추천을 조회한다.
#
# recordedAt은 서버 응답 헤더의 Date를 기준으로 만든다. 폰 시계가 틀어져 있어도
# "미래 시각"으로 거절되지 않으며, recordedAt을 무시하는 최신 서버에서도 그대로 동작한다.
#
# 사용법:
#   bash drive-sim.sh                        # 기본값(EC2, 강남역에서 서울만남휴게소 방향 남하)
#   BASE=http://localhost:8080 bash drive-sim.sh
#   LAT=36.28 LON=127.67 BEARING=180 bash drive-sim.sh
#
# 시작 좌표는 반드시 실제 도로 위여야 한다. 산지나 도로에서 먼 좌표를 쓰면 주행 상태는
# READY가 되지만 카카오 Routing이 출발지를 도로에 스냅하지 못해 전부 실패한다.
set -u

BASE="${BASE:-http://13.124.158.105:8080}"
LAT="${LAT:-37.497900}"     # 시작 위도(기본: 강남역)
LON="${LON:-127.027600}"    # 시작 경도
BEARING="${BEARING:-163}"   # 진행 방향(도, 북=0 시계방향)
SPEED="${SPEED:-25}"        # m/s (25 = 90km/h, 서버 상한 55.5)
POINTS="${POINTS:-6}"       # 전송 좌표 수 (최소 5)
INTERVAL="${INTERVAL:-1}"   # 좌표 간 간격(정수 초, 서버 상한 10)
ACC="${ACC:-8.0}"           # GPS 정확도 반경(m, 서버 상한 50)
LAG="${LAG:-2}"             # recordedAt을 서버 시각보다 앞당길 초

show() {
  if command -v jq >/dev/null 2>&1; then jq .; else cat; echo; fi
}

# epoch seconds -> ISO8601 UTC. GNU date와 BSD/busybox date를 모두 시도한다.
iso() {
  date -u -d "@$1" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null \
    || date -u -r "$1" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null
}

echo "== BASE: $BASE"

echo "== health"
HEALTH_HEADERS=$(curl -sS -m 5 -D - -o /tmp/drive-sim-health.$$ "$BASE/actuator/health") || exit 1
cat /tmp/drive-sim-health.$$; echo
rm -f /tmp/drive-sim-health.$$

SERVER_DATE=$(printf '%s' "$HEALTH_HEADERS" \
  | awk 'tolower($1) == "date:" { sub(/^[^ ]+ /, ""); sub(/\r$/, ""); print; exit }')
BASE_EPOCH=$(date -u -d "$SERVER_DATE" +%s 2>/dev/null) || BASE_EPOCH=""
if [ -z "$BASE_EPOCH" ]; then
  echo "   (서버 Date 헤더 파싱 실패 -> 로컬 시계 사용)"
  BASE_EPOCH=$(date -u +%s)
fi
BASE_EPOCH=$((BASE_EPOCH - LAG))

echo "== POST /api/v1/driving/location x$POINTS (${INTERVAL}s 간격, ${SPEED}m/s, bearing ${BEARING}deg)"
PLAN=$(awk -v lat="$LAT" -v lon="$LON" -v b="$BEARING" -v v="$SPEED" \
           -v n="$POINTS" -v dt="$INTERVAL" -v t0="$BASE_EPOCH" '
  BEGIN {
    rad = 3.141592653589793 / 180
    step = v * dt
    dLat = step * cos(b * rad) / 111320.0
    dLon = step * sin(b * rad) / (111320.0 * cos(lat * rad))
    for (i = 0; i < n; i++)
      printf "%.6f %.6f %d\n", lat + dLat * i, lon + dLon * i, t0 + dt * i
  }')

i=0
while read -r plat plon pepoch; do
  i=$((i + 1))
  [ "$i" -gt 1 ] && sleep "$INTERVAL"
  printf '  #%d %s,%s -> ' "$i" "$plat" "$plon"
  curl -sS -m 5 -X POST "$BASE/api/v1/driving/location" \
    -H 'Content-Type: application/json' \
    -d "{\"latitude\":$plat,\"longitude\":$plon,\"recordedAt\":\"$(iso "$pepoch")\",\"accuracyMeters\":$ACC}"
  echo
done <<EOF
$PLAN
EOF

echo "== GET /api/v1/driving/state"
curl -sS -m 5 "$BASE/api/v1/driving/state" | show

echo "== GET /api/v1/driving/recommendations"
curl -sS -m 20 "$BASE/api/v1/driving/recommendations" | show
