# ILONA — 포팅 매뉴얼 (통합)

졸음운전 감지·개입 시스템 ILONA 의 제출 문서 루트다.
시스템은 **5개 파트**로 나뉘고, 각 파트가 자기 폴더에 상세 매뉴얼을 둔다.

---

## 1. 서비스 URL

**서비스 진입점은 안드로이드 앱이다.** 사용자가 브라우저로 접속하는 웹 서비스가
아니라, 차량 안에서 폰과 Orin 이 같은 망에 붙어 동작한다.

```
사용자 화면 :  앱 실행 → https://<Orin IP>:8443/   (앱이 자동 탐색, 동적 주소)
관리자 화면 :  없음
```

앱은 화면을 WebView 로 띄우고, 그 WebView 가 여는 주소가 위의 것이다.
**사용자가 주소를 입력하거나 볼 일이 없다.**

### 주소가 동적인 이유

폰이 핫스팟을 열고 Orin 이 거기 붙으므로 **Orin 의 IP 를 폰이 그때그때 할당한다.**
고정 도메인을 둘 수 없는 구조다.

| | |
|---|---|
| 예 (테더링) | `https://192.168.49.12:8443/` |
| 예 (공유기) | `https://192.168.0.28:8443/` |

### 앱이 주소를 정하는 방법

| 순서 | 동작 |
|---|---|
| 1 | 지난번 성공한 IP 를 캐시에서 꺼내 시도 (`OrinPrefs` / `last_orin_ip`) |
| 2 | 실패하면 **같은 서브넷 전체를 스캔** (`x.x.x.1`~`254`, 8443 포트, 호스트당 200ms) |
| 3 | 포트가 열린 호스트에 `GET /api/orin/pico` 로 진짜 Orin 인지 확인 |
| 4 | 확인되면 IP 를 캐시하고 `https://<IP>:8443/` 을 WebView 로 로드 |

주소가 바뀌어도 사용자 조작이 없다. Orin 쪽도 새 주소를 인증서 SAN 에 자동
반영한다([`00_시스템_개요.md`](00_시스템_개요.md) §4-1).

주소를 사람이 직접 확인해야 하면 Orin 에서:

```bash
~/start_ilona.sh --status        # 접속 주소 출력
ip -4 -o addr show scope global  # 현재 IP
```

### 그 외 진입점 (기계 간 API)

사람이 브라우저로 여는 화면이 아니다.

| 용도 | 주소 | 성격 |
|---|---|---|
| Orin 상태 조회 | `http://<Orin IP>:8000/api/orin/status` | 동적. 진단용 |
| Orin 탐색 확인용 | `https://<Orin IP>:8443/api/orin/pico` | 동적. 앱이 호출 |
| 휴게소 추천 API | `http://i15A403.p.ssafy.io:8080` | **고정**. Edge 가 호출 |
| 〃 헬스체크 | `http://i15A403.p.ssafy.io:8080/actuator/health` | **고정** |
| 음성 서버 진입점 | `wss://i15a403.p.ssafy.io:8989/ws/voice-stream` | **고정**. Edge 가 호출 |

---

## 2. 먼저 읽을 것

| 순서 | 문서 | 내용 |
|---|---|---|
| 1 | [`00_시스템_개요.md`](00_시스템_개요.md) | 구성도, 파트 경계, **파트 간 의존**, 기동 순서 |
| 2 | [`01_통합_시연_시나리오.md`](01_통합_시연_시나리오.md) | 상태(state) 기준 시연 흐름과 각 파트 동작 |
| 3 | [`02_통합_외부_서비스.md`](02_통합_외부_서비스.md) | 전 파트 외부 서비스 롤업 (가입·키 필요 여부) |
| 4 | 아래 파트별 문서 | 해당 파트를 실제로 세울 때 |

**한 파트만 볼 사람도 `00_시스템_개요.md` §4(파트 간 의존)는 읽어야 한다.**
그 절에 적힌 것들은 자기 파트만 맞춰서는 재현되지 않는 항목이다.

---

## 3. 파트별 문서

| 파트 | 폴더 | 역할 | 소스 |
|---|---|---|---|
| **Edge** | [`Edge/`](Edge/) | Jetson Orin — 감지·개입 판단·인형 오디오·폰 UI 서빙 | `/Edge` |
| **App** | [`App/`](App/) | 안드로이드 — 화면·GPS·지도/전화 인텐트 | `/App` |
| **EC2** | [`EC2/`](EC2/) | 휴게소 추천 API·PostGIS, 음성 외부망 진입점 | `/backend`, `EC2/source/backend` |
| **Voice-Server** | [`Voice-Server/`](Voice-Server/) | STT·LLM·TTS (GPU) | `/Voice-Server` |
| **MCU** | [`MCU/`](MCU/) | Pico 인형 스피커 펌웨어 | `/MCU` |

---

## 4. 제출 항목 대응

| 제출 요건 | 해당 파트 | 위치 |
|---|---|---|
| 빌드·배포 절차 | 전 파트 | 각 폴더 |
| JVM / 웹서버 / WAS / IDE 버전 | **EC2**(Spring Boot·Apache), **App**(Android Studio·JDK) | `EC2/PORTING_MANUAL.md`, `App/…포팅 매뉴얼.md` |
| | Edge·Voice-Server 는 **해당 없음** (Python + uvicorn) | 각 문서에 사유 명시 |
| 빌드 환경변수 | 전 파트 | Edge 108개 · Voice `env.example` · EC2 §5 |
| 배포 시 특이사항 | 전 파트 | 각 문서 + [`00`](00_시스템_개요.md) §4 |
| DB 접속 정보·ERD·계정 | **EC2 만 해당** | `EC2/PORTING_MANUAL.md` |
| **DB 덤프 최신본** | **EC2 만 해당** | [`EC2/database/restplace_latest.sql`](EC2/database/restplace_latest.sql) |
| 외부 서비스 정보 | EC2·Voice-Server·App | [`02_통합_외부_서비스.md`](02_통합_외부_서비스.md) 에 롤업 |
| 시연 시나리오 | 전 파트 | [`01_통합_시연_시나리오.md`](01_통합_시연_시나리오.md) + 파트별 상세 |

**DB 를 쓰는 파트는 EC2 하나뿐이다.** Edge·Voice-Server·App·MCU 는 영속 저장소가
없고, 각 문서에 그 사유를 적어 뒀다.

---

## 5. 저장소 구조

```
/
├── Edge/           Jetson Orin 런타임 + 음성 캡처 + 폰 UI 빌드본 + 운영 스크립트
├── App/            안드로이드 앱 (Gradle)
├── backend/        EC2 휴게소 추천 API (Spring Boot, Maven)
├── Voice-Server/   STT·LLM·TTS 서버
├── MCU/            Pico 펌웨어
└── exec/           ← 이 폴더. 포팅 매뉴얼
    ├── README.md · 00 · 01 · 02
    ├── Edge/ · App/ · EC2/ · Voice-Server/ · MCU/
```

---

## 6. 비밀정보 취급

제출물에는 **비밀값을 넣지 않았다.**

| 항목 | 파트 | 대체 |
|---|---|---|
| HTTPS CA·서버 개인키 | Edge | `scripts/setup_https_cert.sh` 로 생성 |
| DB 비밀번호·API 키·`.env` | EC2 | `PORTING_MANUAL.md` 의 변수 목록 참고 |
| EC2 private key, TLS 개인키 | EC2 | 배포자가 준비 |
| 긴급 연락처 번호 | Edge | `010-xxxx-xxxx` 자리표시자. 배포 시 지정 |

`ILONA_EMERGENCY_CALL_NUMBER` 를 지정하지 않으면 자리표시자가 그대로 나가
전화가 걸리지 않는다. 시연 전에 반드시 설정한다.
