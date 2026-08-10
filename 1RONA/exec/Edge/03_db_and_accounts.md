# Edge — DB · 계정 · 설정값

제출 양식의 "DB 덤프 파일 최신본", "DB 접속 정보 등 프로젝트에 활용되는 주요
계정 및 프로퍼티가 정의된 파일 목록" 항목에 대한 Edge 파트 답변이다.

---

## 1. DB — 해당 없음

**Edge 는 데이터베이스를 쓰지 않는다.** 따라서 DB 덤프 파일도 없고 ERD 도 없다.

| | |
|---|---|
| RDBMS | 없음 |
| ORM | 없음 |
| 접속 정보 | 없음 |
| 덤프 | **해당 없음** |

주행 이력·사용자 데이터의 영속화는 **EC2 백엔드가 담당**한다. 그쪽 제출물에
ERD 와 덤프가 있다.

### Edge 가 남기는 데이터

DB 대신 로컬 파일에 기록한다. 전부 **진단·분석용**이며 제출물에 포함하지 않는다.

| 경로 | 형식 | 내용 | 수명 |
|---|---|---|---|
| `logs/drowsy_phone_test/runs/<run_id>/` | JSONL | 감지·개입·대화 이벤트 | 수동 삭제까지 |
| 〃 `orin_runtime.log` | 텍스트 | 런타임 표준 출력 | 〃 |
| 〃 `edge_voice.log` | 텍스트 | 음성 캡처 프로세스 | 〃 |

런타임 상태는 **메모리에만** 있다. 재시작하면 개입 사다리 레벨·대화 세션이
초기화된다(의도된 동작 — 주행 세션은 재시작을 넘겨 이어질 이유가 없다).

---

## 2. 계정 — 해당 없음

**로그인·토큰·API 키가 필요한 외부 서비스를 쓰지 않는다.**

| 항목 | 상태 |
|---|---|
| 소셜 인증(OAuth) | 미사용 |
| 클라우드 API 키 | 미사용 |
| 지도 API 키 | 미사용 (앱이 인텐트로 실행) |
| 음성 서버 인증 | 없음 (팀 내부망) |
| EC2 백엔드 인증 | 없음 (팀 내부망) |
| 모델 다운로드 계정 | 불필요 (저장소에 포함) |

근거는 `02_external_services.md` 4절.

---

## 3. 비밀정보 — 인증서

유일하게 비밀에 해당하는 것은 **HTTPS 인증서의 개인키**다.

### 3-1. 저장소에 넣지 않았다

`certs/` 는 **의도적으로 제출물에서 제외**했다. `ilona-local-ca.key`(CA 개인키)가
들어 있고, 이것이 유출되면 해당 CA 를 설치한 모든 폰에 대해 누구나 임의 도메인의
유효한 인증서를 만들 수 있다.

### 3-2. 생성 방법

```bash
bash scripts/setup_https_cert.sh <Orin의 IP>
```

| 생성 파일 | 권한 | 성격 |
|---|---|---|
| `certs/https/ilona-local-ca.key` | 600 | **비밀. 배포 금지** |
| `certs/https/ilona-local-ca.crt` | 644 | 공개. 폰에 설치 |
| `certs/https/orin-https.key` | 600 | **비밀** |
| `certs/https/orin-https.crt` | 644 | 공개 |

상세는 `01_build_and_deploy.md` 5-4.

---

## 4. 설정값이 정의된 파일 목록

Edge 의 "프로퍼티"에 해당하는 것들이다.

| 파일 | 성격 | 내용 |
|---|---|---|
| `Edge/ops/start_ilona.sh` | **환경변수 정의 본체** | 기동에 필요한 설정이 전부 여기 내장돼 있다 |
| `Edge/drowsy/config/orin_mvp.yaml` | YAML | 개입 정책 (단계·관찰 창·회복 조건) |
| `Edge/drowsy/config/config.yaml` | YAML | 감지 파라미터 (EAR 임계, 윈도우 크기) |
| `Edge/drowsy/scripts/ilona.service` | systemd | 자동 기동 유닛 |
| `Edge/drowsy/scripts/99-pico-audio.rules` | udev | 인형 장치 고정 경로 |

**환경변수 전체 목록(108개)은 `01_build_and_deploy.md` 6절**에 있다. 새 머신에서
반드시 바꿔야 하는 것은 `(★)` 로 표시했다.

---

## 5. 배포 시 값을 정해야 하는 항목

기본값이 우리 시연 환경 기준이라 다른 환경에서는 바꿔야 한다.

| 환경변수 | 성격 | 비고 |
|---|---|---|
| `ILONA_CAMERA_SOURCE` | 하드웨어 | 카메라 시리얼이 기기마다 다르다 |
| `ILONA_FRONTEND_DIST` | 경로 | 기본값 `/tmp` 는 재부팅에 날아간다 |
| `ILONA_EDGE_VOICE_ROOT` | 경로 | `edge2server` 위치 |
| `ILONA_VOICE_WS_URL` | 주소 | 음성 서버 |
| `ILONA_BACKEND_BASE_URL` | 주소 | EC2 백엔드 |
| `ILONA_EMERGENCY_CALL_NUMBER` | **개인정보** | 아래 참고 |

### 긴급 연락처 번호

4차 개입에서 발신할 번호다. 기본값이 `ops/start_ilona.sh` 에 들어 있으므로
**배포·공개 전에 각자 환경의 번호로 바꾼다.**

```bash
export ILONA_EMERGENCY_CALL_NUMBER=<번호>
export ILONA_EMERGENCY_CALL_INDEX=4      # 0 이면 자동 발신 끔
```

Edge 는 이벤트 로그에 **뒷자리만** 남긴다(`number_suffix`). 전체 번호는 앱이
전화를 걸어야 하므로 WebSocket 페이로드에만 실린다.
