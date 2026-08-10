#!/usr/bin/env bash
# 폰 핫스팟에 붙는다. 스캔이 먹통이면 재부팅 없이 단계적으로 되살린다.
#
#   sudo bash scripts/connect_hotspot.sh Sdh <암호>
#   sudo bash scripts/connect_hotspot.sh Sdh            # 저장된 프로파일 사용
#
# 왜 필요한가
#
# Orin 이 켜져 있는 상태에서 폰 핫스팟을 새로 켜면 스캔에 안 잡혀 연결이 안 된다.
# 지금까지는 재부팅으로 풀었는데, 원인은 RTL8822CE 벤더 드라이버(rtl8822ce.ko,
# 메인라인 rtw88 아님)의 스캔 엔진이 먹통이 되는 것이다. 실측:
#
#     정상        : 5GHz 38개 + 2.4GHz 몇 개
#     먹통        : 연결된 AP 1개만 반환 (드라이버 캐시도 BSS 1)
#     모듈 재로드 : 39개로 즉시 복구
#
# 재부팅(약 60초)이 아니라 모듈 재로드(약 10초)면 된다. 그것도 필요 없을 때가
# 많아서 가벼운 것부터 순서대로 시도한다.
#
# 반드시 유선/이더넷 세션에서 실행해라. Wi-Fi 를 끊으므로 무선 SSH 는 죽는다.

set -uo pipefail

SSID="${1:-}"
PASSWORD="${2:-}"

if [[ "${EUID}" -ne 0 ]]; then
  echo "root 권한이 필요하다:  sudo bash $0 <SSID> [비밀번호]" >&2
  exit 1
fi
if [[ -z "$SSID" ]]; then
  echo "사용법: sudo bash $0 <SSID> [비밀번호]" >&2
  exit 1
fi

WIFI_DEV="$(nmcli -t -f DEVICE,TYPE dev status 2>/dev/null \
            | awk -F: '$2=="wifi"{print $1; exit}')"
WIFI_DEV="${WIFI_DEV:-wlP1p1s0}"

connected_ssid() {
  nmcli -t -f NAME,DEVICE con show --active 2>/dev/null \
    | awk -F: -v d="$WIFI_DEV" '$2==d{print $1; exit}'
}

visible() {
  nmcli -t -f SSID dev wifi list 2>/dev/null | grep -qxF "$SSID"
}

ap_count() {
  nmcli -t -f SSID dev wifi list 2>/dev/null | wc -l
}

try_connect() {
  if [[ -n "$PASSWORD" ]]; then
    nmcli dev wifi connect "$SSID" password "$PASSWORD" >/dev/null 2>&1
  else
    # 저장된 프로파일이 있으면 그것으로, 없으면 비번 없이 시도한다.
    nmcli con up "$SSID" >/dev/null 2>&1 \
      || nmcli dev wifi connect "$SSID" >/dev/null 2>&1
  fi
  [[ "$(connected_ssid)" == "$SSID" ]]
}

report() {
  echo
  echo "붙었다: $SSID"
  ip -4 -o addr show dev "$WIFI_DEV" 2>/dev/null \
    | awk '{print "  주소       : "$4}'
  ip route show dev "$WIFI_DEV" 2>/dev/null \
    | awk '/^default/{print "  게이트웨이 : "$3}'
  iw dev "$WIFI_DEV" link 2>/dev/null \
    | awk '/freq:/{printf "  주파수     : %s MHz (%s)\n", $2, ($2>3000?"5GHz":"2.4GHz")}'
  echo
  echo "다음: 런타임을 지금 시작해야 인증서가 이 주소로 발급된다."
  echo "    bash scripts/restart_runtime_with_pico.sh"
}

# ---- 0단계: 이미 붙어 있나 ---------------------------------------------------
if [[ "$(connected_ssid)" == "$SSID" ]]; then
  echo "이미 $SSID 에 연결돼 있다."
  report
  exit 0
fi

# ---- 1단계: 그냥 시도 --------------------------------------------------------
echo "[1/4] 재스캔 후 연결 시도 (AP $(ap_count)개 보임)"
nmcli dev wifi rescan >/dev/null 2>&1
sleep 5
if try_connect; then
  echo "  성공"
  report
  exit 0
fi
echo "  실패"

# ---- 2단계: 라디오 토글 ------------------------------------------------------
# 스캔 엔진만 살짝 꼬인 경우 이걸로 풀린다. 약 10초.
echo "[2/4] Wi-Fi 라디오 토글"
nmcli radio wifi off >/dev/null 2>&1
sleep 3
nmcli radio wifi on >/dev/null 2>&1
sleep 8
nmcli dev wifi rescan >/dev/null 2>&1
sleep 5
echo "  AP $(ap_count)개 보임"
if try_connect; then
  echo "  성공"
  report
  exit 0
fi
echo "  실패"

# ---- 3단계: 드라이버 모듈 재로드 ----------------------------------------------
# 실측으로 확실히 듣는 방법. 재부팅과 같은 효과인데 10초면 된다.
echo "[3/4] rtl8822ce 모듈 재로드"
nmcli dev disconnect "$WIFI_DEV" >/dev/null 2>&1
sleep 2
modprobe -r rtl8822ce 2>/dev/null
sleep 2
modprobe rtl8822ce 2>/dev/null
sleep 12
nmcli dev wifi rescan >/dev/null 2>&1
sleep 6
echo "  AP $(ap_count)개 보임"
if try_connect; then
  echo "  성공"
  report
  exit 0
fi
echo "  실패"

# ---- 4단계: 숨김 취급으로 직접 시도 -------------------------------------------
# 스캔에 안 보여도 지향성 프로브로 붙는 경우가 있다. no-IR 채널(165 등)이면
# 이것도 통하지 않는다 - 그때는 폰 핫스팟을 2.4GHz 로 내려야 한다.
echo "[4/4] 이름으로 직접 시도 (hidden)"
if [[ -n "$PASSWORD" ]]; then
  nmcli dev wifi connect "$SSID" password "$PASSWORD" hidden yes >/dev/null 2>&1
else
  nmcli dev wifi connect "$SSID" hidden yes >/dev/null 2>&1
fi
if [[ "$(connected_ssid)" == "$SSID" ]]; then
  echo "  성공"
  report
  exit 0
fi

echo
echo "네 단계 모두 실패했다. 확인할 것:" >&2
echo "  - 폰 핫스팟이 실제로 켜져 있나" >&2
echo "  - SSID 대소문자가 정확한가 (지금 값: '$SSID')" >&2
echo "  - 5GHz 라면 2.4GHz 로 내려라. 채널 165 는 이 어댑터에서 no-IR 이라" >&2
echo "    스캔도 연결도 불가능하다 (docs/30 7-B절)" >&2
echo "  - 그래도 안 되면 재부팅" >&2
exit 1
