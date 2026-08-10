#!/usr/bin/env bash
# 폰 핫스팟에 Orin을 붙인 상태에서 실행한다.
#
# 인프라 팀 요청(ORIN_FRONTEND_RISK.md 2-1)은 대역을 3회 재서 고정인지 랜덤인지
# 판별하는 것인데, 같이 봐야 할 것이 두 개 더 있다:
#
#   1. 핫스팟 대역        -> 앱 BASE_URL / nmcli 고정 IP / 인증서 SAN 이 여기 달림
#   2. UDP 123 (NTP)      -> 시계 자동 보정이 테더링에서도 되는지 (RTC 사망 상태)
#   3. 인증서 SAN 적중     -> 지금 주소가 이미 인증서에 있는지, 재발급이 필요한지
#
# 세 번 실행한다: (a) 붙인 직후 (b) 핫스팟 껐다 켠 뒤 (c) 폰 재부팅 뒤.
# 세 번의 대역이 같으면 고정, 하나라도 다르면 랜덤이다.
#
# 결과는 logs/tethering_probe.log 에 누적된다.

set -uo pipefail
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG="$PROJECT_ROOT/logs/tethering_probe.log"
CERT="$PROJECT_ROOT/certs/https/orin-https.crt"
mkdir -p "$(dirname "$LOG")"

say() { printf '%s\n' "$*" | tee -a "$LOG"; }

say ""
say "================ $(date -Is) ================"

# ---- 1. 대역 -----------------------------------------------------------------
# 무선 장치를 명시적으로 고른다. 기본 경로만 보면 안 되는 이유:
# SSH 를 유지하려고 이더넷을 꽂아두면 기본 경로가 이더넷으로 가서, 정작 재려는
# 핫스팟 주소를 놓친다. 인자로 인터페이스를 줄 수도 있다.
IFACE="${1:-$(nmcli -t -f DEVICE,TYPE dev status 2>/dev/null \
              | awk -F: '$2=="wifi"{print $1; exit}')}"
IFACE="${IFACE:-$(ip route | awk '/^default/{print $5; exit}')}"

MYIP="$(ip -4 -o addr show dev "${IFACE:-lo}" 2>/dev/null \
        | awk '{print $4}' | cut -d/ -f1 | head -1)"
# 그 인터페이스로 나가는 게이트웨이. 기본 경로가 다른 장치여도 정확히 잡힌다.
GW="$(ip route show dev "${IFACE:-lo}" 2>/dev/null \
      | awk '/^default/{print $3; exit}')"
[[ -z "${GW:-}" && -n "${MYIP:-}" ]] && \
  GW="$(ip route show dev "$IFACE" 2>/dev/null | awk '/proto (dhcp|kernel)/{print $NF; exit}')"
[[ -z "${GW:-}" ]] && GW="$(ip route | awk -v d="$IFACE" '$0 ~ ("dev "d) && /^default/{print $3; exit}')"
ADDRS="$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9.]+$' | grep -v '^127\.' || true)"
SSID="$(nmcli -t -f NAME,DEVICE con show --active 2>/dev/null \
        | awk -F: -v d="$IFACE" '$2==d{print $1; exit}')"
# 폰이 5GHz 로 켜도 조건에 따라 2.4GHz 로 내려간다. 실제 올라온 밴드를 남긴다.
# 밴드가 서브넷 재추첨을 유발하는지도 이 값으로 판별할 수 있다.
WIFI_INFO="$(iw dev "$IFACE" link 2>/dev/null | awk '
  /freq:/ {f=$2}
  /signal:/ {sig=$2" "$3}
  /tx bitrate:/ {rate=$3" "$4}
  END {if (f) printf "%s MHz (%s), %s, %s", f, (f>3000?"5GHz":"2.4GHz"), rate, sig}')"

say "인터페이스 : ${IFACE:-?}   (SSID: ${SSID:-?})"
say "무선        : ${WIFI_INFO:-?}"
say "게이트웨이 : ${GW:-?}        <- 폰의 핫스팟 주소"
say "Orin 주소  : ${MYIP:-?}"
say "전체 IPv4  : $(echo "$ADDRS" | tr '\n' ' ')"
if [[ -n "${GW:-}" ]]; then
  say "대역       : $(echo "$GW" | cut -d. -f1-3).0/24"
fi

# ---- 2. NTP (UDP 123) --------------------------------------------------------
say ""
say "-- UDP 123 도달성 (시계 자동 보정이 여기 달려 있다) --"
for H in time.bora.net "${GW:-0.0.0.0}" kr.pool.ntp.org; do
  [[ "$H" == "0.0.0.0" ]] && continue
  RESULT="$(timeout 6 python3 -c "
import socket,struct,time,sys
try:
    s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.settimeout(4)
    s.sendto(b'\x1b'+47*b'\0',('$H',123))
    d,_=s.recvfrom(48)
    t=struct.unpack('!12I',d)[10]-2208988800
    print('OK  offset=%+.1fs' % (t-time.time()))
except Exception as e:
    print('실패 (%s)' % type(e).__name__)
" 2>/dev/null || echo "실패")"
  say "  $(printf '%-22s' "$H") $RESULT"
done

# ---- 3. 인증서 SAN 적중 여부 ---------------------------------------------------
say ""
say "-- 인증서 SAN --"
if [[ -s "$CERT" ]] && [[ -n "${MYIP:-}" ]]; then
  if openssl x509 -in "$CERT" -noout -text 2>/dev/null \
      | grep -q "IP Address:$MYIP\b"; then
    say "  $MYIP 는 현재 인증서에 이미 있음 -> 재발급 불필요"
  else
    say "  $MYIP 가 인증서에 없음 -> 런타임 시작 시 자동 재발급된다"
    say "  (CA 는 재사용되므로 폰에 CA 재설치는 필요 없다)"
  fi
else
  say "  인증서 또는 주소를 읽지 못했다"
fi

# ---- 4. 다음에 할 일 ----------------------------------------------------------
say ""
say "-- 다음 --"
say "  앱이 접속할 주소: https://${MYIP:-<Orin주소>}:8443/"
say "  런타임은 '핫스팟에 붙은 뒤에' 시작해야 인증서가 이 주소로 발급된다."
say "  3회 결과의 게이트웨이가 모두 같으면 고정, 다르면 랜덤이다."
say ""
