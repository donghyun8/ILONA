#!/usr/bin/env bash
# ILONA 시연 큐 콘솔 — 기본 서비스와 분리된 별도 실행 스크립트.
#
#   ~/demo_console.sh          시연 모드 켜고 콘솔 진입 (종료 시 자동 복귀)
#
# 숫자 키 하나로 로나 대사를 인형에서 재생한다. 시나리오 순서대로 1~9.
# 기본 서비스(감지·캘리브레이션·앱 화면)는 그대로 돌고, 실감지의 자동 개입
# 발화와 마이크만 잠근다 — 시연 중 음성 서버로 나가는 트래픽이 0이 된다.
#
# 전제: 런타임이 떠 있어야 한다 (systemd 자동 기동). 이 콘솔은 제어만 한다.

set -u
BASE="http://127.0.0.1:${ILONA_ORIN_PORT:-8000}"
NEXT=1   # 다음 예정 큐 하이라이트
LOG_GLOB="${ILONA_PROJECT_ROOT:-${HOME:-/home/orin}/ilona-drowsy}/logs/drowsy_phone_test/runs/*"

say()  { printf '%s\n' "$*"; }
post() { curl -s -X POST --max-time "${2:-10}" "$BASE$1"; }

# 큐 정의: 키 -> API name / 표시 대사 / 종류
declare -A CUE_NAME=(
  [1]=s1_greeting [2]=s2_wake1 [3]=s2_ack [4]=s3_wake2 [5]=s3_wake3
  [6]=s3_reststop [7]=s3_chat [8]=s3_joke_q [9]=s3_joke_a
)
# 왼쪽 = 시연자/발표자의 신호(이때 누른다), 오른쪽 = 로나가 말할 대사.
declare -A CUE_TEXT=(
  [1]='시연자 "로나야 집가자" 직후      → 조심히 운전해 아빠!'
  [2]='선글라스 끼고 꾸벅꾸벅 x2 보이면 → 아빠 일어나. (1차·점멸)'
  [3]='시연자 "아빠 일어났어" 직후      → 깼으니 다행이야 계속 잘 봐줘.'
  [4]='Scene3 첫 꾸벅 보이면           → 아빠 자지마 (2차·점멸)'
  [5]='발표자 멘트 중 "과연"쯤 졸면     → 아빠 자지말라고! (3차·점멸)'
  [6]='시연자 "진짜 안잘게" 직후        → 쉼터 안내 → 끝나면 지도 자동 전환'
  [7]='폰에 지도 뜬 것 확인 후          → 아빠 조는거 아니지? 얘기할까?'
  [8]='시연자 "재밌는거 하나만" 직후    → 세상에서 가장 뜨거운 과일은?'
  [9]='시연자 "천도복숭아!" 직후        → 정답!! ㅋㅋㅋㅋ'
)

demo_off() {
  curl -s -X POST --max-time 8 -H "Content-Type: application/json" \
    -d '{"enabled": false}' "$BASE/api/orin/debug/demo" >/dev/null 2>&1 || true
  say ""
  say "시연 모드 해제 — 평소 동작으로 복귀했다."
}
# q 든 Ctrl-C 든 죽든, 콘솔이 끝나면 반드시 평소 모드로 돌아간다.
trap demo_off EXIT

# 앱이 응답(ACK)했는지 로그에서 확인한다. recent_events 는 20건만 보관하고
# voice_listen_probe 가 초당 여러 건 찍혀서 ACK 가 금세 밀려난다 - 파일을 본다.
check_ack() {
  local pattern="$1" since="$2"
  sleep 2.5
  local hit
  hit=$(grep -h "$pattern" "$LOG_GLOB"/*.jsonl 2>/dev/null \
        | python3 -c "
import sys, json, time
since = float('$since')
rows = []
for line in sys.stdin:
    try: e = json.loads(line)
    except Exception: continue
    ev = e.get('event') if isinstance(e.get('event'), dict) else e
    ts = ev.get('timestamp')
    if ts and float(ts) >= since:
        rows.append((ev.get('type'), ev.get('reason')))
if rows:
    ty, reason = rows[-1]
    ok = 'placed' in str(ty) or 'launched' in str(ty)
    print(('     ✓ 앱 ACK: ' if ok else '     ✗ 앱 실패: ') + str(ty) + (f' ({reason})' if reason else ''))
else:
    print('     … 앱 ACK 없음 - 앱이 이벤트를 못 받았거나 구버전 빌드')
" 2>/dev/null)
  [ -n "$hit" ] && say "$hit"
}

banner() {
  clear
  say "┌──────────────── ILONA 시연 큐 콘솔 ────────────────┐"
  say "  쓰는 법: 왼쪽 신호가 나오는 순간 숫자 키 하나 (엔터 불필요)"
  say "  ▶ 표시가 다음 차례. 순서 안 지켜도 되고, 씹히면 같은 키 다시."
  say ""
  for k in 1 2 3 4 5 6 7 8 9; do
    local mark="  "
    [ "$k" = "$NEXT" ] && mark="▶ "
    say "  $mark$k  ${CUE_TEXT[$k]}"
  done
  say ""
  say "    c 긴급 전화 발신 (4차 개입)   m 지도만 재발사(6 실패 시)"
  say "    0 재생 즉시 중지(비상)        s 화면 새로고침"
  say "    q 종료 → 평소 동작 자동 복귀"
  say "└────────────────────────────────────────────────────┘"
}

preflight() {
  say "── 사전점검 ──"
  local status
  status=$(curl -s --max-time 6 "$BASE/api/orin/debug/demo" 2>/dev/null)
  if [ -z "$status" ]; then
    say "✗ 런타임이 응답하지 않는다. 먼저 서비스가 떠 있어야 한다."
    say "  (sudo systemctl status ilona)"
    exit 1
  fi
  printf '%s' "$status" | python3 -c "
import sys, json
d = json.load(sys.stdin)
print('  인형 스피커:', '준비됨' if d.get('pico') else '없음 (소리 안 남!)')
missing = fallback = 0
for cue in d.get('cues', []):
    if not cue['ready']:
        missing += 1
        print(f'  ✗ {cue[\"key\"]}번 대사 WAV 없음: {cue[\"line\"]}')
    elif cue['fallback']:
        fallback += 1
if fallback:
    print(f'  ! 개입 큐 {fallback}개는 레벨 경고 WAV 로 폴백 (대사 렌더 도착 전 리허설용)')
if not missing and not fallback:
    print('  ✓ 대사 WAV 9개 전부 준비됨')
"
  # 캘리브레이션 상태 - 앱은 캘리가 끝나야 지도/전화 이벤트를 처리한다
  # (실측 2026-08-09). 캘리 전에 큐를 쏘면 발사는 되는데 폰이 무반응이라
  # "고장났다"로 오해하게 된다.
  curl -s --max-time 6 "$BASE/api/orin/status" 2>/dev/null | python3 -c "
import sys, json
try:
    mode = json.load(sys.stdin).get('pipeline', {}).get('mode')
except Exception:
    mode = None
if mode in ('stabilizing', 'monitoring'):
    print('  ✓ 캘리브레이션 완료 - 지도·전화 이벤트가 폰에서 처리된다')
else:
    print(f'  ⚠ 캘리브레이션 미완료 (현재: {mode})')
    print('     폰에서 캘리를 먼저 끝내라. 안 그러면 큐 6 지도·긴급 전화가')
    print('     발사는 되는데 폰이 아무 반응을 하지 않는다.')
" 2>/dev/null

  # 시연 모드 ON
  RESULT=$(curl -s -X POST --max-time 8 -H "Content-Type: application/json" \
    -d '{"enabled": true}' "$BASE/api/orin/debug/demo")
  say "  ✓ 시연 모드 ON (실개입 동결·마이크 정지 — 서버 트래픽 0)"
  # 휴게소 추천 예열 - 큐 6 의 지도 전환에 필요. 15초 시뮬이 뒤에서 돈다.
  curl -s -X POST --max-time 6 "$BASE/api/orin/rest-area/test" >/dev/null 2>&1 \
    && say "  ✓ 휴게소 추천 예열 시작 (경부 시뮬 15초 — Scene3 전에 끝난다)" \
    || say "  ! 휴게소 추천 예열 실패 — 큐 6 지도가 blocked 로 나올 수 있다"
  say ""
  say "── 알아둘 것 ──"
  say "  · 이 콘솔은 리모컨이다 - 서비스는 그대로 돌고, 여기서 재생 명령만 쏜다"
  say "  · 시연 모드 동안: 실감지가 인형을 멋대로 말하게 하지 않고, 마이크도 꺼져"
  say "    있어 시연자·발표자 말이 서버로 안 나간다"
  say "  · q 나 Ctrl-C 로 끝내면 자동으로 평소 동작에 복귀한다"
  say ""
  say "아무 키나 누르면 콘솔로 들어간다."
  read -rsn1
}

fire() {
  local key="$1" name="${CUE_NAME[$1]}"
  if [ "$key" = "6" ]; then
    # 재생이 끝난 뒤 지도를 쏜다 - 재생 중 지도가 뜨면 문장이 잘린다(실측).
    say "  ▶ 재생 중... (끝나면 지도 전환)"
    post "/api/orin/debug/demo/cue?name=$name&wait=true" 25 | python3 -c "
import sys, json
d = json.load(sys.stdin)
print('  ' + ('✓ 재생 완료' if d.get('ok') else '✗ ' + str(d.get('reason'))))"
    post "/api/orin/debug/demo/map" 8 | python3 -c "
import sys, json
d = json.load(sys.stdin)
nav = d.get('navigation', {})
if d.get('ok'):
    print(f'  ✓ 지도 전환 발사 → 앱 {d.get(\"orin_ws_clients\")}대 ({nav.get(\"name\", \"?\")})')
else:
    print(f'  ✗ 지도 차단: {nav.get(\"blocked_reason\")} (앱 {d.get(\"orin_ws_clients\")}대)')"
  else
    post "/api/orin/debug/demo/cue?name=$name" 10 | python3 -c "
import sys, json
d = json.load(sys.stdin)
if d.get('ok'):
    extra = ' (폴백 WAV)' if d.get('used_fallback') else ''
    print('  ▶ ' + d.get('line', '') + extra)
else:
    print('  ✗ ' + str(d.get('reason')))"
  fi
  NEXT=$(( key < 9 ? key + 1 : 9 ))
}

preflight
while true; do
  banner
  read -rsn1 key
  case "$key" in
    [1-9]) fire "$key"; sleep 1.2 ;;
    0) post "/api/orin/debug/demo/stop" 6 >/dev/null; say "  ■ 정지"; sleep 0.6 ;;
    m) T0=$(date +%s)
       post "/api/orin/debug/demo/map" 8 >/dev/null; say "  ↗ 지도 재발사"
       check_ack "rest_stop_guidance_launched\|rest_stop_guidance_launch_failed" "$T0"
       sleep 0.8 ;;
    c) T0=$(date +%s)
       post "/api/orin/debug/demo/call" 8 | python3 -c "
import sys, json
d = json.load(sys.stdin)
if d.get('ok'):
    print(f'  ☎ 긴급 전화 발신 → 앱 {d.get(\"orin_ws_clients\")}대 (...{d.get(\"number_suffix\")})')
else:
    print('  ✗ ' + str(d.get('reason')))"
       check_ack "emergency_call_placed\|emergency_call_failed" "$T0"
       sleep 1.5 ;;
    s) : ;;   # banner 만 다시
    q) exit 0 ;;
  esac
done
