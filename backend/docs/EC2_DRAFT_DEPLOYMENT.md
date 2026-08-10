# Phase 8A-Fast EC2 수동 배포 가이드

이 문서는 Ubuntu 기반 단일 EC2에서 Spring Boot app과 PostgreSQL/PostGIS를 Docker Compose로 실행하는 Fast-Track 기능 검증 절차입니다. Nginx, HTTPS, 도메인, CI/CD와 운영 자동화는 포함하지 않습니다.

HTTPS가 없는 8080 초안은 제한된 팀 검증용입니다. 일반 사용자에게 공개하지 마십시오.

## A. 사전 준비

다음을 사용자가 직접 준비합니다.

- EC2 public IPv4 또는 public DNS
- EC2 접속용 `.pem` 파일
- Git 저장소 접근 권한
- 카카오 REST API 키
- 한국도로공사 OpenOASIS API 키
- 강한 DB 비밀번호
- 사용자 PC의 현재 공인 IP

실제 비밀값, `.pem` 내용, AWS 키를 채팅·Git·README·이 문서에 기록하지 마십시오. 저장소의 예시 값은 실제 비밀값이 아닙니다.

source build와 app·PostGIS 동시 실행을 고려해 RAM 2GB 이상, 디스크 여유 10GB 이상을 권장합니다. 이는 절대 요구사항이 아니며 데이터와 트래픽에 따라 조정해야 합니다.

## B. AWS 보안 그룹

최소 인바운드 규칙은 다음과 같습니다.

| 용도 | 프로토콜/포트 | Source |
|---|---|---|
| SSH | TCP 22 | 사용자 공인 IP/32 |
| Fast-Track app | TCP 8080 | 사용자 또는 팀 공인 IP/32 |

다음 구성은 Fast-Track에서도 권장하지 않습니다.

- SSH 22를 `0.0.0.0/0`에 공개
- HTTP 8080을 `0.0.0.0/0`에 공개
- PostgreSQL 5432를 보안 그룹이나 Compose host port로 공개

현재 HTTPS와 인증 프록시가 없으므로 8080은 반드시 제한된 IP에서만 접근하게 합니다. 공인 IP가 바뀌면 보안 그룹 Source를 새 IP/32로 갱신해야 합니다.

## C. SSH 접속

사용자 PC의 shell에서 키 권한을 제한하고 접속합니다.

```bash
chmod 400 project-key.pem
ssh -i project-key.pem ubuntu@EC2_PUBLIC_IP
```

`project-key.pem`과 `EC2_PUBLIC_IP`는 예시입니다. 실제 AMI에 따라 로그인 사용자는 `ubuntu`, `ec2-user` 등으로 다를 수 있으므로 AWS 인스턴스 연결 안내를 확인합니다.

## D. Ubuntu에 Docker 설치

아래 절차는 Docker 공식 Ubuntu apt repository 방식을 요약한 것입니다. 실행 전에 현재 공식 문서를 다시 확인하십시오.

- Docker Engine Ubuntu 설치: <https://docs.docker.com/engine/install/ubuntu/>
- Linux 설치 후 설정: <https://docs.docker.com/engine/install/linux-postinstall/>

충돌 가능한 기존 패키지가 있으면 먼저 제거합니다.

```bash
sudo apt remove docker.io docker-compose docker-compose-v2 docker-doc podman-docker containerd runc
```

패키지가 설치되어 있지 않다는 메시지는 정상입니다. Docker 공식 GPG key와 repository를 등록합니다.

```bash
sudo apt update
sudo apt install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
  -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc

sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF

sudo apt update
sudo apt install -y \
  docker-ce \
  docker-ce-cli \
  containerd.io \
  docker-buildx-plugin \
  docker-compose-plugin
```

설치를 확인합니다.

```bash
sudo systemctl status docker
sudo docker run --rm hello-world
docker --version
docker compose version
```

일반 사용자로 Docker를 실행하려면 다음 명령을 사용하고 로그아웃한 뒤 다시 SSH로 접속합니다.

```bash
sudo usermod -aG docker "$USER"
exit
```

재접속 후 확인합니다.

```bash
docker run --rm hello-world
docker compose version
```

`docker` 그룹은 Docker daemon에 대한 높은 권한을 부여합니다. 서버 사용자 계정을 제한하고 신뢰할 수 없는 사용자에게 그룹 권한을 주지 마십시오. 그룹 적용 전에는 필요한 Docker 명령 앞에 사용자가 직접 `sudo`를 붙일 수 있지만 저장소 스크립트는 `sudo`를 하드코딩하지 않습니다.

## E. 저장소 clone

```bash
git clone <REPOSITORY_URL>
cd S15P11A403/backend
```

private GitLab 저장소라면 Personal Access Token, SSH deploy key 또는 이미 인증된 clone 방식 중 팀 정책에 맞는 방법을 선택합니다. 실제 token이나 private key를 shell history, 문서 또는 Git 파일에 저장하지 마십시오.

이미 clone한 저장소는 올바른 브랜치와 최신 상태인지 확인합니다.

```bash
git branch --show-current
git pull
```

### 배포 브랜치와 되돌리기

두 브랜치를 나눠 둡니다. 이전 동작을 보존한 상태로 새 동작을 배포하기 위한 것입니다.

| 브랜치 | 내용 |
| --- | --- |
| `feature/backend-mvp` | 이전 동작. `recordedAt` 필수, 시각 검증 시 400 `INVALID_RECORDED_AT`, 사전 계산 없음 |
| `feature/backend-edge-alignment` | 현재 동작. 서버 수신 시각 기준(ADR-019), 추천 사전 계산(ADR-020·ADR-021) |

새 동작으로 전환합니다.

```bash
git fetch origin
git checkout feature/backend-edge-alignment
git pull
bash scripts/ec2/deploy.sh
```

전환이 실제로 반영됐는지는 추천 응답의 새 필드로 확인합니다. `cached`, `snapshotAgeMillis`, `stale`이 보이면 새 빌드입니다.

```bash
curl -s http://localhost:8080/api/v1/driving/recommendations | grep -o '"cached"'
```

이전 동작으로 되돌립니다. DB는 `postgis-data` volume에 남아 있어 장소 데이터를 다시 동기화할 필요가 없습니다.

```bash
git checkout feature/backend-mvp
git pull
bash scripts/ec2/deploy.sh
```

되돌릴 때 `.env`는 ignored 파일이라 그대로 유지됩니다. 새 브랜치에서 추가된 `APP_RECOMMENDATION_PREWARM_*` 항목이 남아 있어도 이전 빌드는 그 값을 읽지 않으므로 문제가 없습니다.

**엣지 담당자와의 순서**: 엣지의 시각 필드 관련 작업(`docs/EDGE_INTEGRATION.md` P0의 3-1 항목들)은 이 전환이 끝난 뒤에 적용해야 합니다. 이전 빌드에서는 `recordedAt`이 여전히 필수이므로, 먼저 적용하면 좌표가 400으로 거부됩니다.

## F. `.env` 생성

추적 가능한 예시를 ignored 실제 파일로 복사합니다.

```bash
cp .env.ec2.example .env
nano .env
chmod 600 .env
```

최소한 다음 값을 실제 값으로 채웁니다.

```dotenv
APP_PORT=8080

DB_NAME=restplace
DB_USER=restplace
DB_PASSWORD=CHANGE_ME_TO_A_STRONG_PASSWORD

KOREA_EXPRESSWAY_API_KEY=
KAKAO_MOBILITY_BASE_URL=https://apis-navi.kakaomobility.com
KAKAO_MOBILITY_REST_API_KEY=

KAKAO_MOBILITY_RADIUS_METERS=10000
KAKAO_MOBILITY_MAX_DESTINATIONS=5
APP_RECOMMENDATION_MAX_RESULTS=3

JAVA_TOOL_OPTIONS=-XX:MaxRAMPercentage=70.0
```

`CHANGE_ME_TO_A_STRONG_PASSWORD`를 실제 강한 비밀번호로 교체하고 두 API 키를 모두 입력합니다. 카카오 주소는 일반 다중 목적지 API의 기본 host이며 특별한 검증 환경이 아니면 그대로 둡니다. `.env`를 `git add` 또는 commit하지 마십시오. 확인할 때 값을 출력하지 않고 권한과 Git ignore만 확인합니다.

```bash
stat -c '%a %n' .env
git check-ignore -v .env
```

## G. 배포

배포 스크립트는 필수 파일·Docker·`.env`·비밀값 존재를 확인하고, image build, app/PostGIS 기동, 최대 120초 health polling을 수행합니다.

```bash
bash scripts/ec2/deploy.sh
```

스크립트는 실제 비밀값 대신 다음처럼 configured 여부만 출력합니다.

```text
DB_PASSWORD: configured
KOREA_EXPRESSWAY_API_KEY: configured
KAKAO_MOBILITY_REST_API_KEY: configured
```

스크립트가 실패하면 수동으로 상태를 확인할 수 있습니다.

```bash
docker compose -f compose.ec2-draft.yml build
docker compose -f compose.ec2-draft.yml up -d
docker compose -f compose.ec2-draft.yml ps
docker compose -f compose.ec2-draft.yml logs --tail=200 app
docker compose -f compose.ec2-draft.yml logs --tail=200 postgis
```

app은 PostGIS가 healthy가 된 뒤 시작하고, Flyway가 V1~V3 migration을 적용합니다. `place-sync`는 profile로 분리되어 일반 `up`에서 자동 실행되지 않습니다.

## H. 한국도로공사 휴게소 동기화

배포 성공 후 기존 Phase 4.5 executable JAR CLI를 one-shot container로 실행합니다.

```bash
bash scripts/ec2/sync-places.sh
```

내부 명령은 다음과 같은 명시적 실행이며 일반 app 프로세스를 변경하거나 종료하지 않습니다.

```bash
docker compose -f compose.ec2-draft.yml run --rm place-sync
```

성공 시 CLI exit code 0을 확인하고 `KOREA_EXPRESSWAY`의 `REST_AREA` 행이 0보다 큰지 검사합니다. 외부 API 데이터는 바뀔 수 있으므로 203건 같은 특정 수치를 보장하지 않습니다.

수동 count 확인도 DB 비밀번호를 command argument에 넣지 않고 DB container의 local socket과 environment를 사용합니다.

```bash
docker compose -f compose.ec2-draft.yml exec -T postgis sh -c \
  'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "
   SELECT count(*)
   FROM places
   WHERE source = '\''KOREA_EXPRESSWAY'\''
     AND category = '\''REST_AREA'\'';"'
```

동시에 여러 sync를 실행하지 마십시오. 일반 웹 서버는 `KOREA_EXPRESSWAY_SYNC_ENABLED=false`로 기동하며 API 키가 있어도 자동 sync하지 않습니다.

## I. EC2 내부 검증

```bash
bash scripts/ec2/verify.sh
```

이 스크립트는 다음을 검증합니다.

- Compose app/PostGIS 상태와 container health
- `/actuator/health`의 전체 상태 `UP`
- health의 DB component `UP`
- 추천 endpoint HTTP 200과 `recommendations` 필드
- GPS가 없는 재기동 직후라면 `status=NO_LOCATION`, `recommendations=[]`

`jq`는 필요하지 않으며 Docker, curl과 기본 shell만 사용합니다. 현재 Actuator web exposure는 `health`만 허용하며 `env`, `configprops`, `beans`, `heapdump`, `threaddump`, `loggers`를 공개하지 않습니다.

## J. 사용자 PC에서 외부 검증

먼저 health를 확인합니다.

```powershell
Invoke-RestMethod `
  -Method Get `
  -Uri "http://EC2_PUBLIC_IP:8080/actuator/health"
```

GPS는 현재 시각 직전부터 4초 이상의 관찰 구간이 되도록 5개를 생성합니다. 아래 예시는 약 1초 간격의 서로 다른 `recordedAt` 값을 사용하므로 요청 사이에 별도 대기하지 않습니다.

```powershell
$base = [DateTimeOffset]::UtcNow.AddSeconds(-5)

$points = @(
    @{ latitude = 37.459930; longitude = 127.039700; recordedAt = $base.AddSeconds(0).ToString("o"); accuracyMeters = 5.0 },
    @{ latitude = 37.459932; longitude = 127.039800; recordedAt = $base.AddSeconds(1).ToString("o"); accuracyMeters = 5.0 },
    @{ latitude = 37.459934; longitude = 127.039900; recordedAt = $base.AddSeconds(2).ToString("o"); accuracyMeters = 5.0 },
    @{ latitude = 37.459936; longitude = 127.040000; recordedAt = $base.AddSeconds(3).ToString("o"); accuracyMeters = 5.0 },
    @{ latitude = 37.459938; longitude = 127.040100; recordedAt = $base.AddSeconds(4).ToString("o"); accuracyMeters = 5.0 }
)

foreach ($point in $points) {
    Invoke-RestMethod `
      -Method Post `
      -Uri "http://EC2_PUBLIC_IP:8080/api/v1/driving/location" `
      -ContentType "application/json" `
      -Body ($point | ConvertTo-Json)
}
```

오래 전에 생성한 고정 timestamp를 재사용하지 마십시오. 명령 직전에 `$base`를 다시 만들고 15초 안에 전송합니다.

추천 API를 호출합니다.

```powershell
Invoke-RestMethod `
  -Method Get `
  -Uri "http://EC2_PUBLIC_IP:8080/api/v1/driving/recommendations"
```

정상 데이터가 있으면 `status=READY`, 최대 3개 추천과 성공 추천의 `roadDistanceMeters`, `etaSeconds`, `etaMinutes`를 확인합니다. 장소 데이터, 현재 위치, 진행 방향과 카카오 경로 결과에 따라 `NO_CANDIDATES` 또는 `NO_ROUTABLE_CANDIDATES`와 빈 추천이 반환될 수 있습니다.

카카오 키가 없거나 인증에 실패하면 추천 Routing은 `503 ROUTING_UNAVAILABLE`이 될 수 있지만 서버 자체 기동 정책과는 별개입니다. 기능 MVP 검증에서는 두 API 키를 모두 설정하십시오.

## K. 로그와 문제 해결

기본 상태와 로그 명령:

```bash
docker compose -f compose.ec2-draft.yml ps
docker compose -f compose.ec2-draft.yml logs --tail=200 app
docker compose -f compose.ec2-draft.yml logs --tail=200 postgis
docker compose -f compose.ec2-draft.yml logs -f app
docker system df
df -h
free -h
```

Compose는 app과 PostGIS 로그에 10MB 파일, 최대 3개 회전 제한을 적용합니다.

| 문제 | 확인 명령 | 가능한 원인·조치 |
|---|---|---|
| DB 인증 실패 | `logs --tail=200 app postgis` | 기존 volume은 최초 비밀번호를 유지합니다. `.env`만 바꾸지 말고 DB role 비밀번호를 명시적으로 변경하거나 의도적 초기화를 검토합니다. |
| API 키 누락 | `bash scripts/ec2/deploy.sh`의 사전 검사 | 실제 값을 출력하지 않는 configured 여부를 확인한 뒤 `.env`를 다시 편집합니다. |
| 카카오 인증 실패 | `logs --tail=200 app` | REST API 키 종류, 오탈자, 카카오 설정 상태를 확인합니다. Authorization 값은 출력하지 않습니다. |
| healthcheck 실패 | `docker inspect "$(docker compose -f compose.ec2-draft.yml ps -q app)"` | app 시작 지연, DB 연결, migration 실패 또는 8080 내부 응답을 확인합니다. |
| 메모리 부족 | `free -h`, `docker stats --no-stream`, `dmesg -T \| tail` | 더 큰 인스턴스 또는 JVM 상한 조정을 검토합니다. |
| 디스크 부족 | `df -h`, `docker system df` | 불필요한 build cache와 오래된 image를 확인합니다. named volume은 검토 없이 삭제하지 않습니다. |
| 8080 외부 접속 실패 | EC2 내부 `curl http://127.0.0.1:8080/actuator/health` | app port, 보안 그룹의 사용자 IP/32, EC2 public IP/DNS를 확인합니다. |
| 보안 그룹 미개방 | AWS 콘솔 인바운드 규칙 확인 | 8080 Source가 현재 사용자 또는 팀 IP/32인지 확인합니다. |
| Docker 권한 거부 | `id`, `groups`, `ls -l /var/run/docker.sock` | `docker` 그룹 추가 후 로그아웃·재접속하거나 사용자가 직접 `sudo`를 사용합니다. |

가장 안전한 존재 확인은 실제 값을 출력하지 않는 배포 스크립트를 사용하는 것입니다.

## L. 재배포

코드 변경 후:

```bash
git pull
docker compose -f compose.ec2-draft.yml up -d --build
docker compose -f compose.ec2-draft.yml ps
bash scripts/ec2/verify.sh
```

동일 Compose project의 `postgis-data` named volume은 유지되고 Flyway는 미적용 migration만 실행합니다.

## M. 종료와 데이터 삭제

container와 network만 제거하고 DB volume을 유지합니다.

```bash
docker compose -f compose.ec2-draft.yml down
```

다음 명령은 DB volume과 동기화한 장소 데이터를 함께 삭제합니다.

```bash
docker compose -f compose.ec2-draft.yml down -v
```

> **위험:** `down -v`는 현재 EC2의 PostGIS 데이터와 장소 데이터를 복구 불가능하게 삭제할 수 있습니다. 백업과 삭제 대상을 확인한 의도적 초기화가 아니라면 실행하지 마십시오.
