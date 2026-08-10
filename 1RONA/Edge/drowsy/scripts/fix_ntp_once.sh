#!/usr/bin/env bash
# 시계 자동 동기화를 영구적으로 고친다. **한 번만** 실행하면 된다.
#
#   sudo bash scripts/fix_ntp_once.sh
#
# 왜 필요한가
# -----------
# 이 Jetson 은 RTC 배터리가 죽어 부팅 시 시계가 과거로 간다. 실측(2026-08-07 부팅):
#
#     RTC time            : 1970-01-01
#     부팅 직후 시스템 시각: 2026-06-06 00:40   <- systemd 가 최소값으로 끌어올린 것
#
# 2026-06-06 은 HTTPS 서버 인증서의 notBefore(2026-08-05)보다 앞이라, 폰이
# "certificate is not yet valid" 로 거부한다. GPS 가 secure context 를 잃고 통째로
# 죽는다. EC2 는 우리가 보내는 recordedAt 을 과거로 보고 추천을 stale 처리한다.
#
# systemd-timesyncd 는 이미 enabled + active 인데 동기화가 안 됐다. 서버 목록이
# 문제였다. 실측:
#
#     time.google.com    timeout      kr.pool.ntp.org    timeout
#     time.cloudflare.com timeout      ntp.kornet.net     timeout
#     0.fr.pool.ntp.org  timeout       time.kriss.re.kr   timeout
#     time.apple.com     timeout       ntp.ubuntu.com     timeout
#     time.bora.net      OK            time.windows.com   OK
#     <기본 게이트웨이>   OK
#
# 이 망은 특정 서버만 허용하는 것으로 보인다. 시연장이나 테더링에서는 또 다를
# 수 있으므로, 아래에서 후보를 하나씩 찔러보고 **실제로 응답하는 것만** 기록한다.
# 그래서 망이 바뀌면 이 스크립트를 다시 한 번 돌리면 된다.
#
# 파일명에 zz- 를 붙이는 이유
# ---------------------------
# /etc/systemd/timesyncd.conf.d/nv-fallback-ntp.conf 가 이미 있다(NVIDIA 제공).
# drop-in 은 사전순으로 적용되고 뒤가 이긴다. 'ilona.conf' 는 'nv-' 보다 앞이라
# 같은 키를 쓰면 덮어써진다. 'zz-' 로 확실히 뒤에 놓는다.

set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "root 권한이 필요하다:  sudo bash $0" >&2
  exit 1
fi

CONF_DIR=/etc/systemd/timesyncd.conf.d
CONF="$CONF_DIR/zz-ilona-ntp.conf"

GATEWAY="$(ip route | awk '/^default/{print $3; exit}' || true)"

# 후보를 하나씩 찔러보고 응답하는 것만 남긴다. 망마다 허용 목록이 다르므로
# 하드코딩하면 시연장에서 조용히 실패한다.
probe_ntp() {
  timeout 5 python3 - "$1" <<'PY' 2>/dev/null
import socket, struct, sys
host = sys.argv[1]
try:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(3)
    s.sendto(b"\x1b" + 47 * b"\0", (host, 123))
    s.recvfrom(48)
except Exception:
    sys.exit(1)
PY
}

CANDIDATES=(time.bora.net time.windows.com time.google.com kr.pool.ntp.org
            time.cloudflare.com pool.ntp.org)
[[ -n "${GATEWAY:-}" ]] && CANDIDATES=("${CANDIDATES[@]}" "$GATEWAY")

declare -a WORKING=()
echo "NTP 후보 탐지 중..."
for host in "${CANDIDATES[@]}"; do
  if probe_ntp "$host"; then
    echo "    $host  OK"
    WORKING+=("$host")
  else
    echo "    $host  차단"
  fi
done
echo

if [[ ${#WORKING[@]} -eq 0 ]]; then
  echo "❌ 응답하는 NTP 서버가 하나도 없다. 이 망은 UDP 123 을 전부 막는다." >&2
  echo "   설정을 바꾸지 않고 종료한다. 다른 망에서 다시 실행해라." >&2
  echo "   ⚠ systemd-time-wait-sync 는 절대 켜지 마라 - 부팅이 멈춘다." >&2
  exit 1
fi

mkdir -p "$CONF_DIR"
{
  echo "[Time]"
  echo "# $(date -Is) 에 이 망에서 실측으로 확인된 서버만 기록한다."
  echo "# 망이 바뀌면 scripts/fix_ntp_once.sh 를 다시 실행하면 갱신된다."
  echo "NTP=${WORKING[*]}"
  echo "FallbackNTP=${WORKING[0]}"
} > "$CONF"

echo "작성: $CONF"
sed 's/^/    /' "$CONF"
echo

systemctl restart systemd-timesyncd

echo "동기화 대기 중 (최대 60초)..."
for _ in $(seq 1 60); do
  if timedatectl show -p NTPSynchronized --value | grep -q '^yes$'; then
    echo
    echo "✅ 동기화 성공"
    timedatectl status | sed 's/^/    /'
    echo
    echo "다음 단계 — 부팅 시 시계가 맞은 뒤에 서비스가 뜨도록:"
    echo "    sudo systemctl enable systemd-time-wait-sync.service"
    echo
    echo "설정은 재부팅해도 남는다. 다시 실행할 필요는 없다."
    echo "다만 시연장·테더링으로 망이 바뀌면 한 번 더 돌려라 - 허용 서버가 다르다."
    exit 0
  fi
  sleep 1
done

echo
echo "❌ 60초 안에 동기화되지 않았다. 설정 파일은 그대로 두고 아래를 확인해라:" >&2
echo "    journalctl -u systemd-timesyncd -n 20 --no-pager" >&2
echo "    (망이 UDP 123 을 전부 막는 경우일 수 있다)" >&2
echo
echo "⚠ systemd-time-wait-sync 는 켜지 마라. 동기화가 안 되면 부팅이 지연된다." >&2
exit 1
