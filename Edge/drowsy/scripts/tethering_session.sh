#!/usr/bin/env bash
# 테더링 측정을 SSH 가 끊긴 상태에서도 진행한다.
#
#   bash scripts/tethering_session.sh          # 20분간 15초 간격
#   bash scripts/tethering_session.sh 30 20    # 30분간 20초 간격
#
# 왜 필요한가
# -----------
# 이 세션은 노트북(70.12.246.33)에서 Orin(70.12.247.84)으로 SSH 로 붙어 있다.
# Orin 의 Wi-Fi 를 폰 핫스팟으로 바꾸는 순간 SSH 가 끊기고, Orin 이 새로 받은
# 주소를 모르기 때문에 다시 붙을 수도 없다(mDNS 도 지금은 깨져 있다).
#
# 그래서 측정을 미리 걸어두고 네트워크를 바꾼다. 결과는 파일에 쌓이므로
# 나중에 원래 망으로 돌아와 읽으면 된다.
#
# 안전장치
# --------
# 지정한 시간이 지나면 원래 Wi-Fi 연결을 강제로 되살린다. 핫스팟이 사라져도
# NetworkManager 가 자동 복귀하지 않는 경우에 대비한 것이다. 이게 없으면
# 헤드리스 상태에서 Orin 에 접근할 방법이 없어진다.
#
# 이더넷을 꽂을 수 있으면 그게 더 낫다
# ------------------------------------
# 유선으로 SSH 를 유지한 채 Wi-Fi 만 핫스팟으로 옮기면 세션이 안 끊긴다.
# probe_tethering.sh 는 무선 인터페이스를 명시적으로 보므로 그 구성에서도
# 핫스팟 주소를 정확히 잰다. 케이블이 있으면 이 스크립트는 필요 없다.

set -uo pipefail
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG="$PROJECT_ROOT/logs/tethering_probe.log"
DURATION_MIN="${1:-20}"
INTERVAL_SEC="${2:-15}"

# 지금 붙어 있는 Wi-Fi 연결 이름. 끝나면 이걸로 되돌린다.
HOME_CON="$(nmcli -t -f NAME,TYPE con show --active 2>/dev/null \
            | awk -F: '$2=="802-11-wireless"{print $1; exit}')"

if [[ -z "${HOME_CON:-}" ]]; then
  echo "현재 활성 Wi-Fi 연결을 찾지 못했다. 복귀 안전장치 없이 진행하려면" >&2
  echo "probe_tethering.sh 를 직접 반복 실행해라." >&2
  exit 1
fi

mkdir -p "$(dirname "$LOG")"

run_loop() {
  local deadline=$(( SECONDS + DURATION_MIN * 60 ))
  {
    echo ""
    echo "############ 테더링 측정 세션 시작 $(date -Is) ############"
    echo "  복귀 대상 Wi-Fi : $HOME_CON"
    echo "  지속            : ${DURATION_MIN}분 / ${INTERVAL_SEC}초 간격"
  } >> "$LOG"

  while (( SECONDS < deadline )); do
    bash "$PROJECT_ROOT/scripts/probe_tethering.sh" >/dev/null 2>&1
    sleep "$INTERVAL_SEC"
  done

  {
    echo ""
    echo "############ 세션 종료. 원래 Wi-Fi 로 복귀 시도 $(date -Is) ############"
  } >> "$LOG"
  nmcli con up "$HOME_CON" >>"$LOG" 2>&1
  sleep 5
  bash "$PROJECT_ROOT/scripts/probe_tethering.sh" >/dev/null 2>&1
  echo "복귀 완료 $(date -Is)" >> "$LOG"
}

export -f run_loop 2>/dev/null || true
setsid nohup bash -c "
  PROJECT_ROOT='$PROJECT_ROOT'
  LOG='$LOG'
  DURATION_MIN=$DURATION_MIN
  INTERVAL_SEC=$INTERVAL_SEC
  HOME_CON='$HOME_CON'
  SECONDS=0
  $(declare -f run_loop)
  run_loop
" >/dev/null 2>&1 &

echo "백그라운드 측정 시작 (PID $!)"
echo "  로그      : $LOG"
echo "  지속      : ${DURATION_MIN}분 (${INTERVAL_SEC}초 간격)"
echo "  복귀 대상 : $HOME_CON"
echo ""
echo "이제 Orin 의 Wi-Fi 를 폰 핫스팟으로 바꿔라. SSH 가 끊겨도 측정은 계속된다."
echo ""
echo "순서:"
echo "  1) 핫스팟 연결                      -> 2분 대기"
echo "  2) 폰에서 핫스팟 껐다 켜기          -> 2분 대기"
echo "  3) 폰 재부팅                        -> 3분 대기"
echo "  4) ${DURATION_MIN}분이 지나면 자동으로 '$HOME_CON' 으로 복귀한다"
echo ""
echo "복귀 후 다시 SSH 로 붙어서:"
echo "  grep -E '게이트웨이|Orin 주소|SSID' $LOG"
