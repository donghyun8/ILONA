# 실제 동작용 시작 매뉴얼 (평소 운용)

목표: 실감지 → 개입 사다리 → 대화까지 **실제 서비스 흐름**으로 돌리기.
포팅·상세 설정은 `~/ilona-drowsy/docs/34_porting_manual_20260807.md`.

## 0. 원칙: 전원만 꽂으면 된다

systemd 자동 기동이 실부팅으로 검증돼 있다. 부팅 → 네트워크 자동 접속 →
시계 동기 → 인증서 자동 갱신 → 런타임 기동까지 사람 손이 필요 없다.

```bash
~/start_ilona.sh --status     # 상태 확인 (언제든 안전)
sudo systemctl restart ilona  # 재시작
sudo systemctl stop ilona     # 완전 정지 (이후 수동 스크립트 사용 가능)
```

⚠ 유닛이 살아 있는 동안 `~/start_ilona.sh` 를 직접 실행하지 말 것 —
systemd 와 서로 죽고 살리는 루프가 된다. 재시작은 `systemctl restart`.

## 1. 켜기 → 확인

1. (폰 테더링이면) 핫스팟 먼저 → Orin 전원. 2~3분 대기
2. `~/start_ilona.sh --status` 에서 볼 것:
   - `음성 캡처: 서버 연결 연결됨` — 대화 가능 상태
   - `인형 스피커: 사용 / writer 살아있음`
   - `[경고] 로그가 다른 run...` 이 없을 것

## 2. 폰 연결 (실서비스 흐름)

`https://<Orin IP>:8443` → 캘리브레이션 → "안전운전 부탁해요" → 가운데 버튼 =
실시간 영상 (×로 닫기 전까지 유지). 앱이 붙으면 GPS 1Hz 전송·이벤트 수신이
시작된다.

## 3. 실감지·개입 사다리 (자동)

캘리브레이션 완료 후 모니터링 상태에서 졸음 판정이 돌고, 개입은 자동이다:
1차 캐시 경고(85ms) → 2차부터 서버 생성 문장 → 3차에 휴게소 안내 + 네이버지도
→ (설정 시) 비상 통화. 회복은 CLEAR 3연속.

- 강제 시험: `curl -X POST http://127.0.0.1:8000/api/orin/debug/level1-warning`
- 인형 시험: `curl -X POST 'http://127.0.0.1:8000/api/orin/pico/test?level=1'`
  (LED: 경고=점멸, 대화=점등)

## 4. 대화

- **시동어 모드(기본)**: "헤이 자비스" 후 말하기
- **자유 대화**: 폰에서 `/conversation` 페이지 → 대화 시작 버튼 → 그냥 말하기
- 응답은 인형에서 (폰 무음 정상). 서버가 12초 내 응답을 시작하지 않으면 화면에
  "응답 시간 초과"가 뜨고 자동 재청취한다
- 짧은 발화(0.3초급)는 무응답이 정상 — 한 문장으로

## 5. 의존성 — 뭐가 없으면 뭐가 죽나

| 없는 것 | 죽는 것 | 사는 것 |
|---|---|---|
| 음성 서버(노트북) | 대화, 2차+ 생성 문장 | 감지, 1차 경고, 2차+ 캐시 WAV 폴백(4초) |
| EC2 | 휴게소 추천, GPS 업로드 | 감지·경고·대화 전부 |
| 폰 | 화면·GPS·지도·통화 | 감지·경고 (인형으로) |
| 인형(Pico) | 인형 소리·LED | 폰 오디오로 자동 폴백 |

음성 서버 주소는 기동 시 자동 선택: 노트북 직결(`70.12.246.24`) → 안 되면
EC2 터널. 강제하려면 `ILONA_VOICE_WS_URL=... sudo systemctl restart ilona` 아닌
`/etc/systemd/system/ilona.service` 는 그대로 두고 `~/start_ilona.sh` 의 주석 참고.

## 6. 자주 쓰는 점검

```bash
~/start_ilona.sh --status                          # 종합 상태
journalctl -u ilona -f                             # 실시간 로그
curl -s localhost:8000/api/orin/status | python3 -m json.tool | less
tail -f ~/ilona-drowsy/logs/drowsy_phone_test/runs/<최신>/runtime_stderr.log
```

문제 증상별 문서 색인: `docs/34` §10 (증상 → 해당 문서 표).
