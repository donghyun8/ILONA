# exec/Edge — 포팅 매뉴얼 (Edge 파트)

ILONA 졸음 운전 감지·개입 시스템의 **Edge(Jetson Orin Nano)** 파트 제출 문서다.
소스는 `Edge/` 에 있다.

---

## 제출 항목 대응표

| 제출 요건 | 문서 | Edge 해당 여부 |
|---|---|---|
| 클론 이후 빌드·배포 절차 | `01_build_and_deploy.md` | ○ |
| 사용 제품·버전 (JVM/웹서버/WAS/IDE) | `01` §3 | **대부분 해당 없음** — Python/uvicorn 단독. §3-1 에 사유 |
| 빌드 시 사용되는 환경변수 | `01` §6 | ○ 전체 108개 |
| 배포 시 특이사항 | `01` §5, §9 | ○ 실제 겪은 함정 위주 |
| DB 접속 정보·주요 계정 | `03_db_and_accounts.md` | **해당 없음** — 사유 명시 |
| 프로퍼티 정의 파일 목록 | `03` §4 | ○ |
| 외부 서비스 가입·활용 정보 | `02_external_services.md` | ○ **가입 필요 서비스 없음** |
| DB 덤프 최신본 | `03` §1 | **해당 없음** — DB 미사용 |
| 시연 시나리오 | `04_demo_scenario.md` | ○ |
| (추가) 앱 파트와의 연동 계약 | `05_app_interface.md` | ○ 앱이 별도 제출이라 경계를 남긴다 |

---

## 문서

| 파일 | 내용 |
|---|---|
| `01_build_and_deploy.md` | 하드웨어 전제, 버전, 빌드, 배포 전 필수 설정, 환경변수 전체, 실행·자동기동, 검증, 특이사항 |
| `02_external_services.md` | EC2 백엔드, 음성 서버, 앱, 지도·전화 인텐트, NTP, 오픈소스 모델 |
| `03_db_and_accounts.md` | DB·계정 해당 없음 사유, 인증서 취급, 설정 파일 목록 |
| `04_demo_scenario.md` | 장면별 시연 진행 + Edge 담당 동작 |
| `05_app_interface.md` | Edge ↔ App 경계 — 인증서, 캘리브레이션, WebSocket 이벤트·ACK, GPS 중계 |

---

## 빠른 시작

```bash
# 1. 빌드
cd Edge/drowsy && python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt -r requirements-orin-camera.txt
cd ../edge2server && python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. 배포 전 필수 (01 §5)
sudo bash ../drowsy/scripts/fix_ntp_once.sh          # 시계
sudo cp ../drowsy/scripts/99-pico-audio.rules /etc/udev/rules.d/
bash ../drowsy/scripts/setup_https_cert.sh <IP>      # 인증서 생성
sudo cp ../drowsy/scripts/50-ilona-cert-dispatcher \
        /etc/NetworkManager/dispatcher.d/50-ilona-cert     # 주소 변경 추적(권장)
sudo chown root:root /etc/NetworkManager/dispatcher.d/50-ilona-cert
sudo chmod 755       /etc/NetworkManager/dispatcher.d/50-ilona-cert

# 3. 자동 기동 등록
sudo cp ../drowsy/scripts/ilona.service /etc/systemd/system/
sudo systemctl enable --now ilona

# 4. 확인
curl -s http://127.0.0.1:8000/api/orin/status | jq
```

**건너뛰면 안 되는 것** — 시계(RTC 없음), 카메라 by-id 경로, 프론트 dist 경로.
전부 `01` §5 에 사유가 있다.

---

## 참고

`Edge/drowsy/docs/` 에 설계·트러블슈팅 기록 40편이 있다. 이 매뉴얼은 그중
포팅에 필요한 부분을 제출 양식에 맞춰 재구성한 것이다.
