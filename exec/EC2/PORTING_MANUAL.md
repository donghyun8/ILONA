# EC2 포팅 매뉴얼

기준 구현: 2026-08-09 현재 `/home/ubuntu/S15P11A403`와 실행 중인 EC2

## 1. 범위와 역할

이 EC2는 다음 두 경로를 제공합니다.

| 경로 | EC2 역할 | 데이터 경로 |
|---|---|---|
| GPS 기반 휴게소 추천 | Spring Boot API 실행, PostGIS 검색, 외부 Routing 호출 | Orin → EC2:8080 → Spring Boot → PostGIS/Kakao |
| 외부망 음성 연결 | TLS 종료, WebSocket/HTTP reverse proxy, 역 SSH 수신 | Orin → EC2:8989 → EC2 127.0.0.1:8988 → 노트북:8000 |

8989 경로에서 EC2는 음성 모델을 실행하지 않습니다. Apache가 WSS를 종료한 뒤 노트북이 만든 SSH 터널로 전달할 뿐입니다.

현재 시연 경로는 WebRTC/coturn이 아닙니다. EC2에 남아 있는 Node.js signaling, coturn, Nginx 443은 이 문서의 배포 대상에서 제외합니다.

## 2. 기준 소스

| 항목 | 값 |
|---|---|
| GitLab | `https://lab.ssafy.com/s15-webmobile3-sub1/S15P11A403.git` |
| 기준 branch | `feature/backend-edge-alignment` |
| 확인 commit | `7209031a21739564408f3f6dab1f755632efcca4` |
| API source root | `exec/EC2/source/backend/` |
| EC2 제출 자료 | `exec/EC2/` |

클론:

```bash
git clone https://lab.ssafy.com/s15-webmobile3-sub1/S15P11A403.git
cd S15P11A403
git checkout feature/backend-edge-alignment
cd exec/EC2/source/backend
```

최종 제출 branch가 바뀌면 위 branch와 commit만 실제 제출 기준으로 갱신합니다.

## 3. 제품과 버전

| 구분 | 현재 확인값 |
|---|---|
| EC2 OS | Ubuntu 24.04.4 LTS, x86_64 |
| Docker Engine | 29.7.1 |
| Docker Compose | v5.3.1 |
| JVM | Eclipse Temurin OpenJDK 21.0.11+10 LTS |
| Java build target | Java 21 |
| Maven | Maven Wrapper 3.9.16 |
| Spring Boot | 4.0.7 |
| WAS | Spring Boot embedded Tomcat 11.0.22 |
| MyBatis Spring Boot Starter | 4.0.1 |
| PostgreSQL | 17.5 |
| PostGIS | 3.5.2 |
| DB image | `postgis/postgis:17-3.5` |
| Apache HTTP Server | 2.4.66, custom prefix `/opt/httpd` |
| OpenSSH | 9.6p1 |

Dockerfile의 build/runtime 이미지는 각각 `eclipse-temurin:21-jdk`와 `eclipse-temurin:21-jre`입니다. 현재 태그는 patch version에 고정되어 있지 않으므로 완전히 동일한 장기 재현이 필요하면 최종 제출 시 image digest를 고정해야 합니다.

EC2 host에 Java나 Maven을 설치할 필요는 없습니다. Docker builder 안에서 Maven Wrapper로 빌드합니다.

현재 Apache의 configure 옵션:

```text
./configure
  --prefix=/opt/httpd
  --enable-module=so
  --enable-rewrite
  --enable-so
  --enable-proxy
  --enable-proxy-balancer
  --enable-mods-shared=all
  --enable-ssl
```

## 4. 소스와 설정 파일 목록

| 경로 | 용도 |
|---|---|
| `exec/EC2/source/backend/pom.xml` | Java 21, Spring Boot, MyBatis, Flyway, PostgreSQL, 테스트 의존성 |
| `exec/EC2/source/backend/.mvn/wrapper/`, `exec/EC2/source/backend/mvnw` | Maven 3.9.16 재현 빌드 |
| `exec/EC2/source/backend/Dockerfile` | Java 21 multi-stage build |
| `exec/EC2/source/backend/compose.ec2-draft.yml` | app, PostGIS, one-shot place-sync |
| `exec/EC2/source/backend/.env.ec2.example` | 비밀값 없는 환경 변수 템플릿 |
| `exec/EC2/source/backend/src/main/resources/application.yml` | DB, GPS, 추천, 외부 API 기본 설정 |
| `exec/EC2/source/backend/src/main/resources/db/migration/` | Flyway V1~V3 schema |
| `exec/EC2/source/backend/src/main/resources/mapper/` | MyBatis SQL mapper |
| `exec/EC2/source/backend/scripts/ec2/deploy.sh` | build, start, health 대기 |
| `exec/EC2/source/backend/scripts/ec2/verify.sh` | container, Actuator, DB, 추천 API 검증 |
| `exec/EC2/source/backend/scripts/ec2/sync-places.sh` | 한국도로공사 휴게소 one-shot 적재 |
| `exec/EC2/database/restplace_latest.sql` | 최신 제출 DB dump |
| `exec/EC2/configs/apache/` | 8989 vhost와 systemd unit |
| `exec/EC2/configs/ssh/` | 역 SSH keepalive |

`exec/EC2/source/backend/.env`는 비밀 파일이며 Git에 올리지 않습니다.

## 5. 환경 변수

### 5.1 배포 시 필수

`exec/EC2/source/backend/.env.ec2.example`을 `exec/EC2/source/backend/.env`로 복사하고 아래 세 값을 반드시 넣습니다.

| 이름 | 설명 | 저장 위치 |
|---|---|---|
| `DB_PASSWORD` | PostGIS 사용자 비밀번호 | `exec/EC2/source/backend/.env` |
| `KOREA_EXPRESSWAY_API_KEY` | 휴게소 위치 동기화용 한국도로공사 key | `exec/EC2/source/backend/.env` |
| `KAKAO_MOBILITY_REST_API_KEY` | 자동차 도로 거리·ETA 계산용 Kakao REST API key | `exec/EC2/source/backend/.env` |

`deploy.sh`는 위 값이 비어 있거나 `CHANGE_ME`이면 중단됩니다. 키와 비밀번호를 문서, shell history, Git commit, Docker image에 넣지 않습니다.

### 5.2 현재 Compose가 전달하는 값

| 이름 | 기본값 | 용도 |
|---|---:|---|
| `APP_PORT` | `8080` | EC2 host publish port |
| `DB_NAME` | `restplace` | PostgreSQL database |
| `DB_USER` | `restplace` | PostgreSQL user |
| `DB_PASSWORD` | 없음 | DB 인증 |
| `KOREA_EXPRESSWAY_API_KEY` | 없음 | 장소 동기화 |
| `KAKAO_MOBILITY_BASE_URL` | `https://apis-navi.kakaomobility.com` | Kakao API base |
| `KAKAO_MOBILITY_REST_API_KEY` | 없음 | Kakao 인증 |
| `KAKAO_MOBILITY_RADIUS_METERS` | `10000` | Kakao 경로 계산 반경 |
| `KAKAO_MOBILITY_MAX_DESTINATIONS` | `5` | 1회 요청 목적지 수 |
| `APP_RECOMMENDATION_MAX_RESULTS` | `3` | 최종 추천 최대 수 |
| `APP_RECOMMENDATION_PREWARM_ENABLED` | `true` | 추천 snapshot 선계산 |
| `APP_RECOMMENDATION_PREWARM_INTERVAL` | `30s` | 선계산 주기 |
| `APP_RECOMMENDATION_PREWARM_SNAPSHOT_MAX_AGE` | `35s` | snapshot freshness |
| `APP_RECOMMENDATION_PREWARM_RATE_LIMITED_BACKOFF` | `5m` | 429 backoff |
| `APP_RECOMMENDATION_PREWARM_AUTH_FAILURE_BACKOFF` | `30m` | 401/403 backoff |
| `JAVA_TOOL_OPTIONS` | `-XX:MaxRAMPercentage=70.0` | JVM memory upper bound |

Compose 내부에서 app은 `DB_HOST=postgis`, `DB_PORT=5432`를 사용합니다. PostGIS 5432는 host에 publish하지 않습니다.

### 5.3 application.yml의 나머지 현재 기본값

다음 값은 현재 Compose에 별도 전달 항목이 없어 기본값으로 동작합니다. 변경하려면 `compose.ec2-draft.yml`의 `x-app-environment`에도 같은 환경 변수를 추가해야 합니다.

| 영역 | 환경 변수와 기본값 |
|---|---|
| Kakao timeout | `KAKAO_MOBILITY_CONNECT_TIMEOUT=3s`, `KAKAO_MOBILITY_READ_TIMEOUT=8s` |
| Kakao priority | `KAKAO_MOBILITY_PRIORITY=TIME` |
| 후보 검색 | `APP_CANDIDATE_SEARCH_RADIUS_METERS=20000.0`, `APP_CANDIDATE_SEARCH_LIMIT=100`, `APP_ROUTING_CANDIDATE_LIMIT=15` |
| 후보 점수 | `APP_CANDIDATE_DISTANCE_WEIGHT=30.0`, `APP_CANDIDATE_DIRECTION_WEIGHT=20.0`, `APP_CANDIDATE_MIN_BEARING_DISTANCE_METERS=1.0` |
| 유형 점수 | 졸음쉼터 50, 휴게소 45, 주차장 30, 카페 15, 편의점 10 |
| 도로공사 API | base `https://data.ex.co.kr`, connect `3s`, read `10s`, page size `100`, max pages `100`, retry `2`, backoff `200ms`, DB batch `200` |
| GPS | buffer `15`, max age `15s`, max accuracy `50m`, max speed `55.5556m/s` |
| GPS 상태 | bearing displacement `20m`, segment max `10s`, stationary `1m/s`·`5m`, minimum `5 points`·`4s` |

현재 DB 실데이터는 한국도로공사 `REST_AREA` 203건입니다. `DROWSINESS_SHELTER` type과 점수는 schema에 있으나 졸음쉼터 외부 provider와 실데이터는 아직 없습니다.

## 6. GPS API와 PostGIS 배포

### 6.1 사전 조건

- Ubuntu 24.04 계열
- Docker Engine과 Compose plugin
- GitLab private repository clone 권한
- EC2에서 `data.ex.co.kr`와 `apis-navi.kakaomobility.com`로 나가는 HTTPS 허용
- `exec/EC2/source/backend/.env`의 세 비밀값 설정

### 6.2 빌드와 기동

```bash
cd S15P11A403/exec/EC2/source/backend
cp .env.ec2.example .env
# editor로 .env의 비밀번호와 API key 입력

chmod +x scripts/ec2/*.sh
bash scripts/ec2/deploy.sh
```

동작:

1. `Dockerfile`로 Spring Boot JAR와 runtime image를 빌드합니다.
2. `restplace-backend:ec2-draft` image를 생성합니다.
3. app과 PostGIS를 시작합니다.
4. 두 container가 healthy가 될 때까지 최대 120초 대기합니다.
5. app은 `restart: unless-stopped`로 재부팅 후 복구됩니다.

host에 JDK 21을 별도로 설치한 경우에만 사용할 수 있는 선택적 수동 빌드 검증:

```bash
cd exec/EC2/source/backend
./mvnw clean test
./mvnw clean package
```

### 6.3 DB 준비

두 방법 중 하나만 선택합니다.

- 제출 시점 데이터 재현: `exec/EC2/database/README.md`의 dump 복원
- 최신 데이터 수집: app/DB 배포 후 `bash scripts/ec2/sync-places.sh`

one-shot sync는 동시에 두 번 실행하지 않습니다. 현재 정책은 `(source, external_place_id)` 기준 upsert-only이며 원본에서 사라진 행을 자동 삭제하지 않습니다.

### 6.4 검증

```bash
cd exec/EC2/source/backend
bash scripts/ec2/verify.sh

curl -sS http://127.0.0.1:8080/actuator/health
docker compose --env-file .env -f compose.ec2-draft.yml ps
docker compose --env-file .env -f compose.ec2-draft.yml logs --tail=200 app
docker compose --env-file .env -f compose.ec2-draft.yml logs --tail=200 postgis
```

기대값은 app·postgis `healthy`, Actuator `status=UP`와 DB component `UP`입니다.

## 7. GPS API 계약

| Method | Path | 역할 |
|---|---|---|
| POST | `/api/v1/driving/location` | GPS 1건 수신, in-memory buffer 저장 |
| GET | `/api/v1/driving/state` | 최근 GPS로 속도·방향·정차 상태 계산 |
| GET | `/api/v1/driving/recommendations` | 현재 주행 기준 최대 3개 휴게소 추천 |
| GET | `/actuator/health` | app과 DB health |

GPS body:

```json
{
  "latitude": 37.459930,
  "longitude": 127.039700,
  "deviceRecordedAt": "2026-08-09T10:00:00+09:00",
  "accuracyMeters": 5.0
}
```

- `latitude`와 `longitude`만 필수입니다.
- 기존 client의 `recordedAt`도 alias로 받습니다.
- 좌표 계산 시각은 장치 timestamp가 아니라 서버 수신 시각입니다.
- GPS buffer는 app 메모리에만 있고 app을 재시작하면 비워집니다.
- 현재 device/session ID가 없어 단일 주행 세션을 전제로 합니다.

추천은 PostGIS의 직선거리 후보 검색 후 Kakao 다중 목적지 자동차 길찾기로 도로 거리와 ETA를 계산합니다. 상태가 `READY`가 아니면 추천이 비거나 `NO_LOCATION` 등이 반환될 수 있습니다.

## 8. Apache 8989 배포

### 8.1 필수 module과 main config

Apache 2.4.66을 `/opt/httpd`에 설치하고 다음 shared modules를 load합니다.

```apache
LoadModule headers_module modules/mod_headers.so
LoadModule proxy_module modules/mod_proxy.so
LoadModule proxy_http_module modules/mod_proxy_http.so
LoadModule proxy_wstunnel_module modules/mod_proxy_wstunnel.so
LoadModule ssl_module modules/mod_ssl.so

Listen 8989
Include conf/extra/httpd-vhosts.conf
```

현재 기능에 필요한 vhost는 `configs/apache/8989-voice-tunnel-vhost.conf.example`입니다. 이 파일을 `/opt/httpd/conf/extra/httpd-vhosts.conf`에 반영합니다.

`ProxyPass /ws`는 반드시 `ProxyPass /`보다 먼저 있어야 WebSocket Upgrade가 `ws://` backend로 전달됩니다.

### 8.2 TLS

현재 domain은 `i15a403.p.ssafy.io`이고 인증서는 `*.p.ssafy.io`입니다.

| 파일 | 현재 경로 |
|---|---|
| server certificate | `/opt/httpd/cert/cert.pem` |
| private key | `/opt/httpd/cert/privkey.pem` |
| chain | `/opt/httpd/cert/chain.pem` |

인증서와 private key는 Git에 넣지 않습니다. 현재 확인된 인증서 만료일은 2026-09-21이므로 그 이후 시연이면 반드시 갱신합니다. Orin은 IP가 아니라 인증서와 일치하는 hostname으로 접속해야 합니다.

### 8.3 systemd와 반영

`configs/apache/httpd.service`를 `/etc/systemd/system/httpd.service`에 설치한 뒤:

```bash
sudo /opt/httpd/bin/httpd -t
sudo systemctl daemon-reload
sudo systemctl enable --now httpd
sudo systemctl reload httpd
sudo systemctl status httpd --no-pager
```

## 9. 역 SSH 구성

### 9.1 EC2 sshd

`configs/ssh/99-tunnel-keepalive.conf`를 `/etc/ssh/sshd_config.d/99-tunnel-keepalive.conf`에 설치합니다.

현재 effective 값:

```text
PubkeyAuthentication yes
PasswordAuthentication no
AllowTcpForwarding yes
GatewayPorts no
ClientAliveInterval 30
ClientAliveCountMax 3
```

`GatewayPorts no`이므로 `-R 8988:...`은 EC2의 `127.0.0.1:8988`에만 바인딩됩니다. 이것이 정상이며 8988을 외부에 열지 않습니다.

```bash
sudo sshd -t
sudo systemctl reload ssh
sudo sshd -T | grep -E 'gatewayports|allowtcpforwarding|passwordauthentication|clientalive'
```

노트북의 public key만 EC2 `ubuntu` 사용자의 `~/.ssh/authorized_keys`에 넣습니다. private key는 노트북 밖으로 복사하지 않습니다.

### 9.2 Windows 노트북

1. `scripts/windows/tunnel.ps1.example`을 `C:\tunnel\tunnel.ps1`로 복사합니다.
2. `KeyPath`와 EC2 주소를 확인합니다.
3. private key ACL을 현재 사용자 읽기만 가능하게 제한합니다.
4. PowerShell에서 먼저 수동 실행합니다.
5. 정상 연결 후 `register-tunnel-task.ps1.example`로 로그인 자동 실행을 등록합니다.

```powershell
icacls "C:\keys\EC2.pem" /inheritance:r /grant:r "$($env:USERNAME):R"

powershell.exe -NoProfile -ExecutionPolicy Bypass `
  -File C:\tunnel\tunnel.ps1 `
  -KeyPath C:\keys\EC2.pem
```

핵심 forwarding은 다음과 같습니다.

```text
ssh -N -R 8988:127.0.0.1:8000 ubuntu@13.124.158.105
```

목적지는 `localhost:8000`이 아니라 반드시 `127.0.0.1:8000`입니다. Windows에서 localhost가 `::1`로 먼저 해석되고 FastAPI가 IPv4만 listen하면 EC2 8988은 열려 보이지만 요청은 502가 됩니다.

노트북의 네트워크가 집 Wi-Fi, 휴대폰 테더링, 카페 Wi-Fi로 바뀌어도 노트북이 EC2 22번으로 outbound SSH를 만들 수 있고 EC2 inbound가 그 public IP를 허용하면 작동합니다. 노트북 자체에 inbound port forwarding이나 Windows 방화벽 inbound 개방은 필요하지 않습니다.

시연 중에는 AC 전원을 연결하고 Windows 절전·최대 절전이 터널과 GPU server를 중단하지 않게 설정합니다.

## 10. 포트와 방화벽

AWS Security Group과 host firewall을 함께 확인합니다.

| Port | 방향/대상 | 공개 여부 | 용도 |
|---|---|---|---|
| TCP 22 | 인터넷 → EC2 sshd | 관리자와 노트북 source만 권장 | 관리 SSH와 노트북 reverse tunnel |
| TCP 8080 | Orin/demo client → EC2 Docker app | 필요한 client source | GPS/추천 API |
| TCP 8989 | Orin/demo client → Apache | 외부 client 접근 허용 | WSS/HTTPS 음성 경로 |
| TCP 8988 | Apache → EC2 loopback sshd | 공개 금지 | reverse forwarding endpoint |
| TCP 5432 | Docker app → Docker PostGIS | 공개 금지 | DB |

현재 EC2 UFW에는 22와 8989가 public allow이지만 8080 rule은 없습니다. 동시에 Docker가 app을 `0.0.0.0:8080`과 `[::]:8080`에 publish하고 있어 Docker iptables 경로가 UFW보다 먼저 적용될 수 있습니다. 따라서 8080 접근 통제는 AWS Security Group에서 반드시 수행하고, `ufw status`만 보고 차단됐다고 판단하지 않습니다.

GPS API에는 현재 별도 인증이 없으므로 8080을 무기한 전 세계에 공개하지 않습니다. 시연 client IP가 고정되지 않으면 시연 시간에만 public 허용 후 다시 제한하거나, 후속 작업으로 인증된 TLS reverse proxy를 붙입니다.

22번을 관리자 고정 IP만 허용하면 카페·테더링으로 public IP가 바뀐 노트북의 역 SSH는 실패합니다. 선택지는 다음 둘 중 하나입니다.

- 시연 전에 노트북의 현재 public IP를 Security Group과 UFW에 추가
- 시연 동안 22를 public 허용하되 password login 금지, key-only, keepalive, 로그인 감시를 유지

8988과 5432는 Security Group/UFW rule을 만들지 않습니다. 현재 WebRTC signaling/coturn의 18080, 3478, 49160–49200은 이 WSS+SSH 시연 구성에 필요하지 않습니다.

## 11. 기동 순서

1. EC2 Docker app과 PostGIS를 기동하고 `verify.sh`를 통과시킵니다.
2. EC2 Apache와 sshd 설정을 검증하고 서비스를 기동합니다.
3. 노트북 FastAPI를 시작하고 `http://127.0.0.1:8000/ready`가 `ready=true`인지 확인합니다.
4. 노트북 reverse SSH script를 시작합니다.
5. EC2에서 `127.0.0.1:8988`과 public 8989를 차례로 검증합니다.
6. Orin GPS client와 음성 client를 시작합니다.

노트북 tunnel이 먼저 붙고 FastAPI 모델이 아직 load 중이면 Apache 502가 잠시 발생할 수 있습니다. tunnel이 없으면 보통 503입니다.

## 12. 운영 확인과 장애 판별

```bash
# GPS API
curl -sS http://127.0.0.1:8080/actuator/health
cd /path/to/S15P11A403/exec/EC2/source/backend
bash scripts/ec2/verify.sh

# reverse tunnel
sudo ss -lntp | grep ':8988'
curl -i http://127.0.0.1:8988/health
curl -i http://127.0.0.1:8988/ready

# Apache public path
curl -i https://i15a403.p.ssafy.io:8989/health
curl -i https://i15a403.p.ssafy.io:8989/ready
wscat -c wss://i15a403.p.ssafy.io:8989/ws/voice-stream

# logs
sudo tail -n 200 /opt/httpd/logs/error_log
sudo tail -n 200 /opt/httpd/logs/access_log
journalctl -u ssh --since '10 minutes ago' --no-pager
```

| 증상 | 판정 |
|---|---|
| 101 | WebSocket Upgrade 성공 |
| 503 | 8988에 tunnel listener가 없음 |
| 502, 8988 LISTEN 있음 | 노트북 backend 미기동·준비 중, 잘못된 localhost 목적지, 중간 절단 |
| 400 on 8989 | HTTPS port에 plain HTTP 사용 |
| 404 on WebSocket path의 curl | 평문 GET이므로 route 존재 판별 불가; wscat 사용 |
| SSH exit 255, remote forwarding failed | 8988 port 점유 또는 이전 session 정리 대기 |

Orin 설정은 base URL `wss://i15a403.p.ssafy.io:8989`를 사용합니다. 현재 client가 base URL을 `/ws/voice-stream`으로 정규화합니다. `/ws/voice`를 명시하면 살아 있는 구 프로토콜로 붙을 수 있으므로 사용하지 않습니다.

## 13. IPv4/IPv6

현재 public DNS는 IPv4 A record와 EC2 public IPv4를 기준으로 구성되어 있습니다. 노트북이나 Orin에 IPv6 주소가 있어도 IPv4 outbound 연결이 함께 가능하면 정상입니다.

순수 IPv6-only 네트워크에서 NAT64/DNS64 없이 A record 목적지로 갈 수 없으면 SSH 22와 WSS 8989 모두 연결되지 않습니다. native IPv6 지원이 필요하면 EC2 VPC/instance에 global IPv6를 부여하고 AAAA record, Security Group IPv6 rule, Apache/sshd listen, 인증서 hostname 경로를 함께 검증해야 합니다.

## 14. 배포 전 보안 체크

- 실제 `exec/EC2/source/backend/.env`와 모든 private key가 Git 추적 대상이 아닌지 확인
- DB 5432와 tunnel 8988이 public listen/SG rule에 없는지 확인
- SSH password login이 꺼져 있고 key login만 가능한지 확인
- 22 source 제한이 현재 노트북 시연망과 충돌하지 않는지 확인
- 8080 Security Group source 범위를 확인
- TLS 인증서 hostname과 만료일 확인
- Apache `ProxyPass /ws`가 `ProxyPass /`보다 위인지 확인
- 노트북 Task Scheduler의 `ExecutionTimeLimit`가 0인지 확인
- 시연 전 노트북 AC 전원과 절전 설정 확인

## 15. 현재 구현의 제한

- GPS buffer는 단일 app process memory이며 재시작 시 사라집니다.
- device/session 구분이 없어 여러 Orin이 동시에 GPS를 보내는 구조가 아닙니다.
- DB 실데이터는 휴게소 203건뿐이며 졸음쉼터 provider는 아직 없습니다.
- GPS API 8080은 현재 plain HTTP이며 application authentication이 없습니다.
- 8989는 non-standard TLS port라 일부 기관·공용망에서 outbound 차단될 수 있습니다.
- voice availability는 EC2뿐 아니라 노트북 전원, FastAPI 준비 상태, SSH tunnel에 의존합니다.
- current domain은 native IPv6 경로가 없습니다.
