# EC2 포팅 자료

기준일: 2026-08-09

이 폴더는 현재 EC2가 실제로 담당하는 두 기능만 재현할 수 있도록 정리한 제출 자료입니다.

1. Jetson Orin의 GPS를 받아 가까운 휴게소를 추천하는 Spring Boot API와 PostGIS
2. 외부 네트워크의 Orin과 RTX 4070 노트북 음성 서버를 연결하는 Apache 8989 TLS 리버스 프록시와 역 SSH 터널

GPS API를 독립적으로 빌드·배포할 수 있도록 `source/backend/`에 Spring Boot 소스와 테스트, Maven Wrapper, Dockerfile, Compose, Flyway migration, EC2 스크립트를 함께 넣었습니다. 실제 비밀값과 빌드 산출물은 제외했습니다.

소스 스냅샷 기준은 branch `feature/backend-edge-alignment`, commit `7209031a21739564408f3f6dab1f755632efcca4`입니다.

## 실제 통신 구조

```text
GPS API
Jetson Orin
    └─ HTTP :8080
        └─ EC2 Docker/Spring Boot
            └─ Docker 내부망 :5432
                └─ PostgreSQL + PostGIS

음성 외부망 연결
Jetson Orin
    └─ WSS :8989
        └─ EC2 Apache TLS
            └─ ws/http://127.0.0.1:8988
                └─ 노트북이 생성한 reverse SSH (-R)
                    └─ 노트북 FastAPI 127.0.0.1:8000
```

8988은 EC2 외부에 개방하지 않습니다. 노트북이 EC2의 SSH 22번으로 아웃바운드 연결을 만들면 EC2 loopback에만 생성됩니다.

## 파일 구성

| 파일 | 역할 |
|---|---|
| `source/backend/` | GPS·휴게소 추천 API 전체 소스와 테스트, Maven·Docker 빌드 파일 |
| `PORTING_MANUAL.md` | 빌드, 환경 변수, DB, 배포, Apache, SSH, 방화벽, 검증 절차 |
| `EXTERNAL_SERVICES.md` | 한국도로공사, 카카오모빌리티, DNS·TLS, GitLab·클라우드 준비 정보 |
| `DEMO_SCENARIO.md` | GPS 추천과 음성 외부망 경로의 시연 순서 |
| `configs/apache/8989-voice-tunnel-vhost.conf.example` | 현재 8989 vhost에서 기능상 필요한 최소 설정 |
| `configs/apache/config.nice` | 현재 Apache 2.4.66의 실제 configure 빌드 옵션 |
| `configs/apache/httpd.service` | 현재 EC2의 Apache systemd unit |
| `configs/ssh/99-tunnel-keepalive.conf` | 죽은 역 SSH 세션을 90초 안에 정리하는 sshd 설정 |
| `scripts/windows/tunnel.ps1.example` | Windows 노트북의 SSH 터널 자동 재접속 예시 |
| `scripts/windows/register-tunnel-task.ps1.example` | 위 스크립트를 로그인 시 자동 실행하는 작업 스케줄러 등록 예시 |
| `database/restplace_latest.sql` | 제출 시점 최신 PostGIS 덤프 |
| `database/README.md` | 덤프 범위와 복원 방법 |

## 이 폴더에서 제외한 것

- RTX 4070 노트북의 FastAPI·STT·LLM·TTS 소스와 모델: 노트북 서버 영역
- Jetson Orin 클라이언트 소스: Edge 영역
- EC2에 설치되어 있으나 현재 시연 경로에서 사용하지 않는 Node.js WebRTC signaling, coturn, Nginx 443 설정
- 실제 `source/backend/.env`, API 키, DB 비밀번호, EC2 private key, TLS private key
- 기존 Gerrit용 Apache `/login` Basic Auth: 8989 프록시 재현에 필요하지 않아 최소 vhost에서 제외

WebRTC/coturn 포트는 이 구성의 필수 포트가 아닙니다. 현재 음성 데이터는 WebRTC가 아니라 WSS가 Apache와 역 SSH 터널을 통과하는 구조입니다.

## 읽는 순서

1. `PORTING_MANUAL.md`의 준비 사항과 포트 표를 확인합니다.
2. `EXTERNAL_SERVICES.md`에 따라 두 외부 API 키와 DNS·TLS를 준비합니다.
3. `database/README.md`에 따라 최신 DB를 복원합니다.
4. `DEMO_SCENARIO.md` 순서로 GPS와 음성 경로를 검증합니다.

