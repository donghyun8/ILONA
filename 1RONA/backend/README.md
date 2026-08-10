# Rest Place Backend

운전자의 GPS 좌표를 바탕으로 전방 휴식 장소를 추천하는 서비스의 백엔드입니다.
현재 구현 범위는 `MVP_BACKEND_IMPLEMENTATION_GUIDE.md`의 Phase 0부터 Phase 7-Fast와 한국도로공사 실데이터를 적재하는 Phase 4.5까지입니다.

EC2 Fast-Track 수동 배포 가이드: [docs/EC2_DRAFT_DEPLOYMENT.md](docs/EC2_DRAFT_DEPLOYMENT.md)

엣지 장치(Jetson Orin) 연동 규칙과 GPS 전송 주기 권장값: [docs/EDGE_INTEGRATION.md](docs/EDGE_INTEGRATION.md)

## 기술 스택

- Java 21
- Spring Boot 4.0
- Spring MVC
- MyBatis
- Bean Validation
- Spring Boot Actuator
- PostgreSQL 17 + PostGIS 3.5
- Flyway
- Docker Compose
- Maven Wrapper

## 사전 요구사항

- JDK 21

프로젝트의 Java 릴리스 타깃과 `.java-version`은 21로 고정되어 있습니다.

별도의 Maven 설치는 필요하지 않습니다. Maven Wrapper가 필요한 Maven 버전을 내려받아 실행합니다.
Git에는 `mvnw`가 실행 모드로 기록되며 `.gitattributes`가 LF 줄바꿈을 보장합니다.

## 테스트

Windows:

```powershell
.\mvnw.cmd test
```

macOS/Linux:

```bash
./mvnw test
```

## 현재 범위의 DB 설정

Phase 1부터 애플리케이션 기동에는 PostgreSQL + PostGIS 연결이 필요합니다.
DataSource와 Flyway는 `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USERNAME`, `DB_PASSWORD` 환경변수로 설정합니다.
비밀번호, API 키, `.env` 파일은 Git에 추가하지 않습니다.

Phase 4에서 MyBatis Mapper와 실제 PostGIS 공간 쿼리를 Testcontainers로 통합 검증합니다.

## Docker 개발 환경

실제 비밀번호와 API 키가 포함된 `.env`는 Git에 추가하지 않습니다. 최초 실행 전에 예시 파일을 복사한 뒤 사용자가 직접 로컬 DB 비밀번호와 카카오디벨로퍼스 REST API 키를 입력합니다.

Windows PowerShell:

```powershell
cd backend
Copy-Item .env.example .env
notepad .env
```

최소 입력값:

```dotenv
DB_PASSWORD=사용자가_설정한_로컬_DB_비밀번호
KAKAO_MOBILITY_REST_API_KEY=카카오디벨로퍼스_REST_API_키
```

macOS/Linux에서는 다음과 같이 복사한 뒤 편집합니다.

```bash
cd backend
cp .env.example .env
```

개발 환경 실행:

```bash
docker compose -f compose.dev.yml up --build --wait
```

`.env` 값은 컨테이너 생성 시 반영됩니다. `app-dev`가 이미 실행 중일 때 `.env`만 수정해도 기존 컨테이너의 환경변수는 자동으로 바뀌지 않습니다. 키나 비밀번호를 수정했다면 DB volume을 유지한 채 컨테이너를 다시 생성합니다.

```powershell
docker compose -f compose.dev.yml down
docker compose -f compose.dev.yml up --build --wait
```

카카오 키 확인 시 실제 값을 출력하지 않습니다. 필요하면 컨테이너 안의 존재 여부만 확인합니다.

```powershell
docker compose -f compose.dev.yml exec -T app-dev sh -c 'test -n "$KAKAO_MOBILITY_REST_API_KEY" && echo configured || echo missing'
```

Spring Boot와 PostGIS가 모두 healthy가 된 후 다음 주소에서 상태를 확인할 수 있습니다.

```bash
curl http://localhost:8080/actuator/health
```

개발 DB의 `5432` 포트는 호스트에 공개하지 않고 Compose 내부 네트워크에서만 사용합니다.

소스 수정 후 컨테이너 안에서 다시 컴파일하면 DevTools가 애플리케이션을 재시작합니다.

```bash
docker compose -f compose.dev.yml exec app-dev ./mvnw compile
```

`/workspace/target`은 named volume의 마운트 지점이므로 컨테이너 안에서는 `clean` 대신 `compile`을 사용합니다.

원격 디버깅이 필요하면 debug override를 함께 사용합니다. 기본 JDWP 포트는 `5005`입니다.

```bash
docker compose -f compose.dev.yml -f compose.debug.yml up --build
```

컨테이너 중지:

```bash
docker compose -f compose.dev.yml down
```

다음 명령은 PostGIS named volume과 적재된 장소 데이터를 삭제하므로 일반 개발·재생성 절차에서 실행하지 않습니다.

```bash
docker compose -f compose.dev.yml down -v
```

PostgreSQL named volume을 최초 생성할 때 사용한 `POSTGRES_PASSWORD`는 volume 내부 DB 사용자의 비밀번호로 저장됩니다. 이후 `.env`의 `DB_PASSWORD`만 변경해도 기존 DB 사용자 비밀번호는 자동으로 바뀌지 않습니다. 기존 volume을 계속 사용하려면 최초 비밀번호를 유지하거나 PostgreSQL의 `ALTER ROLE`로 사용자 비밀번호를 변경해야 합니다. `docker compose down`은 volume을 유지합니다. `docker compose down -v`는 DB volume과 저장 데이터를 삭제하므로 금지합니다.

## 컨테이너 DB와 로컬 Maven 실행

`./mvnw spring-boot:run`은 DB 없이 단독 실행되지 않습니다. 애플리케이션만 IDE나 Maven으로 실행하려면 local DB override로 PostGIS의 포트를 loopback에만 공개합니다.

```bash
docker compose -f compose.dev.yml -f compose.local-db.yml up -d postgis-dev
```

애플리케이션 프로세스에는 다음 환경변수를 설정합니다. `DB_PASSWORD`는 `.env`에 입력한 값과 같아야 합니다.

```text
SPRING_PROFILES_ACTIVE=local
DB_HOST=localhost
DB_PORT=5432
DB_NAME=restplace
DB_USERNAME=restplace
DB_PASSWORD=<local password>
```

환경변수 설정 후 실행:

```bash
./mvnw spring-boot:run
```

Windows에서는 마지막 명령 대신 `.\mvnw.cmd spring-boot:run`을 사용합니다.

## GPS 위치 수신 API

Phase 2에서 단일 주행 세션의 최근 GPS 위치를 메모리에 저장하는 API를 제공합니다.

```http
POST /api/v1/driving/location
Content-Type: application/json
```

요청:

```json
{
  "latitude": 37.123456,
  "longitude": 127.123456,
  "recordedAt": "2026-07-29T22:00:00+09:00",
  "accuracyMeters": 8.0
}
```

성공 응답:

```json
{
  "success": true,
  "data": {
    "accepted": true,
    "bufferedLocationCount": 1,
    "receivedAt": "2026-07-29T13:00:05Z",
    "deviceClockSkewSeconds": 0.42
  },
  "error": null
}
```

`latitude`와 `longitude`만 필수이며 `recordedAt`과 `accuracyMeters`는 선택값입니다.

**좌표의 기준 시각은 서버 수신 시각(`receivedAt`)입니다.** 장치가 보낸 `recordedAt`은 저장도 계산도 하지 않고, 시계 오차 관측용으로만 씁니다. Jetson Orin처럼 RTC가 없는 장치는 부팅 후 NTP 동기화 전까지 절대 시각이 epoch나 마지막 빌드 시각으로 남아 있어 장치 시각을 신뢰할 수 없기 때문입니다. 그래서 `recordedAt`이 1970년이든 1시간 뒤든 좌표는 정상 수신되며, 시각 문제로 400이 발생하지 않습니다.

`deviceClockSkewSeconds`는 `장치 시각 - 서버 시각`이며 `recordedAt`을 보내지 않으면 `null`입니다. 절댓값이 5초를 넘으면 서버 로그에 경고가 남으므로, 엣지 장치의 NTP 동기화 상태를 이 값으로 확인할 수 있습니다.

버퍼 최대 크기의 기본값은 15, 최대 보관 시간은 15초이며 환경변수로 변경할 수 있습니다. 보관 시간도 서버 수신 시각을 기준으로 계산합니다.

```text
APP_GPS_BUFFER_SIZE=15
APP_GPS_MAX_AGE=15s
```

버퍼는 애플리케이션 프로세스 메모리에만 존재하므로 재시작하면 초기화됩니다. 현재 API에는 장치나 세션 식별자가 없으므로 단일 주행 세션을 전제로 하며, 장치별·세션별 분리는 후속 과제입니다.

PowerShell 호출 예시입니다. 시각을 보내지 않아도 되므로 `recordedAt`은 생략할 수 있습니다.

```powershell
$body = @{
    latitude = 37.123456
    longitude = 127.123456
    accuracyMeters = 8.0
} | ConvertTo-Json

Invoke-RestMethod `
    -Method Post `
    -Uri http://localhost:8080/api/v1/driving/location `
    -ContentType "application/json" `
    -Body $body
```

## 주행 상태 조회 API

Phase 3에서는 버퍼에 남아 있는 최근 GPS 좌표로 현재 주행 상태를 계산합니다. 조회 자체는 좌표를 저장하거나 제거하지 않으며, Phase 2의 15초 보관 정책에 따라 오래된 좌표는 버퍼 스냅샷 생성 시 제외됩니다.

```http
GET /api/v1/driving/state
```

READY 응답 예시:

```json
{
  "success": true,
  "data": {
    "state": "READY",
    "calculable": true,
    "speedMetersPerSecond": 8.2,
    "speedKilometersPerHour": 29.52,
    "bearingDegrees": 91.3,
    "stationary": false,
    "confidence": 0.92,
    "observedPointCount": 5,
    "validPointCount": 5,
    "requiredPointCount": 5,
    "observationSeconds": 4.0,
    "requiredObservationSeconds": 4.0,
    "usedPointCount": 5,
    "ignoredPointCount": 0,
    "candidateSegmentCount": 4,
    "usedSegmentCount": 4,
    "ignoredSegmentCount": 0,
    "latestRecordedAt": "2026-07-29T13:00:00Z",
    "unavailableReason": null
  },
  "error": null
}
```

유효 좌표 5개와 관찰 시간 4초를 모두 충족하기 전에는 HTTP 200의 `COLLECTING`, `calculable=false`를 반환합니다. 속도, bearing, stationary, confidence는 명시적인 `null`입니다. `unavailableReason`은 `NO_RECENT_POINTS`, `INSUFFICIENT_POINTS`, `INSUFFICIENT_OBSERVATION_TIME`, `ALL_POINTS_LOW_ACCURACY`, `NO_VALID_SEGMENTS` 중 하나입니다.

계산 정책의 기본값과 환경변수:

```text
APP_GPS_MAX_ACCURACY_METERS=50.0
APP_GPS_MAX_SPEED_METERS_PER_SECOND=55.5556
APP_GPS_MIN_BEARING_DISPLACEMENT_METERS=20.0
APP_GPS_MAX_SEGMENT_DURATION=10s
APP_GPS_STATIONARY_SPEED_THRESHOLD_MPS=1.0
APP_GPS_STATIONARY_DISTANCE_THRESHOLD_METERS=5.0
APP_GPS_MIN_VALID_POINTS=5
APP_GPS_MIN_OBSERVATION_DURATION=4s
```

대표 속도는 원본 인접 구간 중 검증을 통과한 구간 속도의 중앙값입니다. 방향은 최신 유효 좌표와 동일한 연속 유효 구간 체인 안에서, 최신 좌표로부터 20m 이상 떨어진 가장 가까운 과거 좌표를 사용한다. 정확도가 없으면 좌표를 허용하고, 낮은 정확도의 중간 좌표를 건너뛰어 새 구간을 만들지 않습니다.

`confidence`는 유효 좌표 충족도 35%, 유효 구간 비율 30%, 최신 좌표 신선도 20%, 이동·정차 일관성 15%를 합산한 `0..1` 값이며 READY에서만 제공됩니다. 좌표와 구간 카운트는 각각 사용 수와 제외 수의 합이 전체 관측 수와 후보 구간 수가 되도록 구성됩니다.

## 장소 데이터와 PostGIS 반경 검색

Phase 4에서는 `place_types` 기준 테이블과 `places` 장소 테이블을 추가합니다. 위치는 `geography(Point, 4326)`로 저장하므로 한국 전역에서 `ST_DWithin`의 반경과 `ST_Distance` 결과를 meter 단위로 직접 다룰 수 있습니다.

좌표 순서는 다음 계약을 지킵니다.

```text
Java 입력과 결과 필드: latitude, longitude
PostGIS 좌표 생성: ST_MakePoint(longitude, latitude)
SRID: 4326
거리와 반경 단위: meter
```

`NearbyPlaceSearchService`와 MyBatis `PlaceMapper`는 활성 장소와 활성 장소 유형만 검색하고, 선택적인 장소 유형 목록을 적용한 뒤 거리 오름차순과 장소 ID 오름차순으로 결과를 반환합니다. 검색 반경은 `0 < radiusMeters <= 100000`, 결과 제한은 `1 <= limit <= 100`입니다.

Phase 4에는 공개 장소 검색 HTTP API를 추가하지 않습니다. 실제 진행 방향 필터, 후보 점수, Routing API, ETA 및 추천 API는 Phase 5 이후 범위입니다.

## 한국도로공사 휴게소 실데이터 동기화

Phase 4.5는 한국도로공사 OpenOASIS의 `휴게소 위치 조회` API를 수동으로 호출해 휴게소를 정규화하고 `places`에 upsert합니다.

- 공식 데이터 설명: <https://www.data.go.kr/data/15076687/openapi.do>
- OpenOASIS API 정보(API ID 0122): <https://data.ex.co.kr/openapi/basicinfo/openApiInfoM?apiId=0122>
- OpenOASIS 활용 가이드: <https://data.ex.co.kr/guidedown/openoasis_guide.pdf>

인증키는 OpenOASIS에서 발급받고 `KOREA_EXPRESSWAY_API_KEY` 환경변수로만 주입합니다. 실제 키를 `application.yml`, `.env.example`, README, 테스트 또는 Git에 저장하지 않습니다. 일반 서버 기동은 `KOREA_EXPRESSWAY_SYNC_ENABLED=false`가 기본이며 외부 API를 호출하지 않습니다.

설정 가능한 환경변수:

```text
KOREA_EXPRESSWAY_API_KEY=
KOREA_EXPRESSWAY_API_BASE_URL=https://data.ex.co.kr
KOREA_EXPRESSWAY_CONNECT_TIMEOUT=3s
KOREA_EXPRESSWAY_READ_TIMEOUT=10s
KOREA_EXPRESSWAY_PAGE_SIZE=100
KOREA_EXPRESSWAY_MAX_PAGES=100
KOREA_EXPRESSWAY_MAX_RETRIES=2
KOREA_EXPRESSWAY_RETRY_BACKOFF=200ms
KOREA_EXPRESSWAY_BATCH_SIZE=200
KOREA_EXPRESSWAY_SYNC_ENABLED=false
```

일반 개발 서버는 `docker compose up` 또는 DevTools가 포함된 `spring-boot:run`으로 실행합니다. API 키가 없어도 정상 기동하고 외부 sync를 자동 실행하지 않습니다. DevTools restart 경로는 실패 종료 코드를 Maven이나 Docker에 전달하지 않을 수 있으므로 일회성 sync의 공식 실행 방식으로 `spring-boot:run`을 사용하지 않습니다.

일회성 sync는 DevTools가 제외된 executable JAR `target/restplace.jar`로 실행합니다. 먼저 PostGIS를 기동하고 같은 Compose named volume에 JAR을 빌드합니다.

```powershell
$env:DB_PASSWORD = "<로컬 DB 비밀번호>"
$env:KOREA_EXPRESSWAY_API_KEY = "<OpenOASIS에서 발급받은 키>"
$env:KOREA_EXPRESSWAY_SYNC_ENABLED = "true"

docker compose -f compose.dev.yml up -d postgis-dev
docker compose -f compose.dev.yml run --rm --no-deps `
  app-dev ./mvnw -DskipTests package
```

dry-run은 실제 호출·페이지네이션·정규화·통계 집계까지만 수행하고 DB를 변경하지 않습니다.

```powershell
docker compose -f compose.dev.yml run --rm `
  --no-deps `
  -e KOREA_EXPRESSWAY_API_KEY `
  -e KOREA_EXPRESSWAY_SYNC_ENABLED `
  app-dev java -jar target/restplace.jar `
  --spring.main.web-application-type=none `
  --sync-korea-expressway `
  --dry-run

$LASTEXITCODE
```

실제 upsert는 `--dry-run`만 제거해 명시적으로 실행합니다.

```powershell
docker compose -f compose.dev.yml run --rm `
  --no-deps `
  -e KOREA_EXPRESSWAY_API_KEY `
  -e KOREA_EXPRESSWAY_SYNC_ENABLED `
  app-dev java -jar target/restplace.jar `
  --spring.main.web-application-type=none `
  --sync-korea-expressway

$LASTEXITCODE
```

성공하면 프로세스가 종료되며 exit code는 0입니다. API 키 누락, 외부 API 오류, DB 연결·적재 오류 등으로 실패하면 원인 단계가 로그에 기록되고 exit code는 1입니다.

동시에 둘 이상의 실제 sync를 실행하지 마십시오. DB 유일 제약으로 중복 행은 방지되지만 API 요청량과 DB 쓰기 부하는 중복되고 chunk transaction이 교차할 수 있습니다. 이번 Phase는 스케줄러나 분산 잠금을 제공하지 않으며 후속 단계에서 PostgreSQL advisory lock 또는 분산 lock을 검토합니다.

적재 결과 확인:

```sql
SELECT source, category, count(*)
FROM places
WHERE source = 'KOREA_EXPRESSWAY'
GROUP BY source, category
ORDER BY category;

SELECT external_place_id, name,
       ST_Y(geom::geometry) AS latitude,
       ST_X(geom::geometry) AS longitude
FROM places
WHERE source = 'KOREA_EXPRESSWAY'
ORDER BY external_place_id
LIMIT 5;
```

선택한 API는 WGS84 경도 `xValue`와 위도 `yValue`를 제공합니다. 좌표가 없거나 범위를 벗어나거나 `(0,0)`이면 적재에서 제외합니다. 이 endpoint 자체가 휴게소 유형을 보장하므로 모든 정상 레코드는 `REST_AREA`입니다. 응답에 유형 필드가 없어 이 Provider의 `unknownCategoryCount`는 항상 0일 수 있습니다. 방향 필드도 없으므로 괄호 속 목적지를 추측하지 않고 `highwayDirection`, `roadSideHint`를 `UNKNOWN`으로 저장하며 `unsupportedDirectionCount`도 항상 0일 수 있습니다.

두 통계가 모든 Provider에서 무의미한 것은 아닙니다. 향후 졸음쉼터·주차시설은 별도 공식 endpoint와 Provider를 사용하고 실제 유형·방향 필드가 있을 때 해당 통계를 집계해야 합니다. 현재 방향 메타데이터는 Phase 5의 진입 가능성 판정 근거로 신뢰할 수 없습니다.

동기화는 `(source, external_place_id)` 기준 upsert-only입니다. 응답에서 사라진 기존 장소를 삭제·truncate·비활성화하지 않습니다. 전체 수집 성공과 `last_seen` 정책이 설계되기 전까지 삭제 정책은 후속 단계로 남깁니다.

실데이터를 Phase 5 검증에 유지하려면 종료 시 다음 명령을 사용합니다.

```powershell
docker compose -f compose.dev.yml down
```

`docker compose -f compose.dev.yml down -v`는 PostGIS named volume과 적재 데이터를 삭제합니다. 개발 DB를 의도적으로 초기화할 때만 `-v`를 사용하십시오.

### 개발용 샘플 장소

Flyway는 기준 장소 유형만 삽입하며 운영 장소를 포함하지 않습니다. `scripts/dev/seed_places.sql`은 명시적으로 실행할 때만 `DEV_SAMPLE` 출처의 테스트 이름 장소 두 건을 넣는 개발 전용 스크립트입니다. `(source, external_place_id)` 충돌 시 갱신하므로 반복 실행할 수 있습니다.

PowerShell:

```powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new()
Get-Content -Raw -Encoding UTF8 .\scripts\dev\seed_places.sql | docker compose -f compose.dev.yml exec -T postgis-dev sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

SQL 파일은 UTF-8 인코딩입니다. Windows PowerShell에서는 입력 파일을 올바르게 해석하도록 `Get-Content -Encoding UTF8`을 반드시 지정해야 합니다. `$OutputEncoding`은 Docker 프로세스로 전달하는 파이프 출력을 UTF-8로 맞추지만, 이것만 바꾸는 것은 입력 파일 디코딩 문제를 해결하지 못합니다. seed 스크립트는 `(source, external_place_id)` 기준으로 갱신하므로 여러 번 실행해도 중복 데이터가 증가하지 않습니다.

macOS/Linux:

```bash
docker compose -f compose.dev.yml exec -T postgis-dev \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < scripts/dev/seed_places.sql
```

### PostGIS 통합 테스트

Docker Engine을 실행한 상태에서 전체 테스트를 수행합니다.

```bash
./mvnw test
```

통합 테스트는 `postgis/postgis:17-3.5` Testcontainer에 V1~V3 Flyway migration을 적용하고, 실제 `ST_DWithin`, `ST_Distance`, GiST 인덱스, 장소 유형·활성 필터와 DB 제약조건을 검증합니다. Docker를 사용할 수 없으면 이 테스트는 성공으로 건너뛰지 않고 실패합니다.

## Phase 5 Routing 전 후보 축소

Phase 5는 현재 GPS 위치를 중심으로 Phase 4의 PostGIS 반경 검색을 한 번 수행하고, 실제 경로 탐색에 전달할 후보 수를 줄이는 내부 서비스입니다. 공개 API나 외부 routing API 호출은 추가하지 않았습니다.

처리 순서는 다음과 같습니다.

1. GPS 버퍼의 단일 immutable snapshot에서 최신 유효 위치와 주행 상태를 함께 계산합니다.
2. 기본 반경 20km에서 활성 장소를 최대 100개 조회합니다.
3. 장소 유형, 직선거리, 현재 진행 방향을 합산한 사전 점수로 전체 후보를 정렬합니다.
4. 결정적인 tie-break를 적용하고 상위 15개를 Phase 6 routing 입력 후보로 반환합니다.

사전 점수는 다음 식을 사용합니다.

```text
candidatePriorityScore
  = typePriorityScore
  + distanceWeight * (1 - min(distanceMeters / searchRadiusMeters, 1))
  + directionWeight * cos(minimumBearingDifference) * gpsConfidence
```

장소 유형 기본 점수는 `DROWSINESS_SHELTER 50`, `REST_AREA 45`, `PARKING 30`, `CAFE 15`, `CONVENIENCE_STORE 10`입니다. 현재 장소에서 후보까지의 initial bearing과 주행 bearing의 최소 각도 차이를 `0..180도`로 정규화하고 `0..60도`는 `FORWARD`, `60..120도`는 `SIDE`, `120..180도`는 `REAR`로 분류합니다. 경계에서 점수가 급변하지 않도록 방향 기여도에는 cosine을 사용합니다.

`type-scores` 설정은 전체 맵 교체가 아니라 Java 기본 점수에 대한 부분 override입니다. 설정에서 생략한 `PlaceCategory`는 Java 기본 점수를 유지합니다.

주행 상태가 `COLLECTING`이거나 정차 중이거나 bearing이 없으면 방향 분류는 `UNKNOWN`, 방향 기여도는 0입니다. confidence가 낮으면 방향 기여도만 같은 비율로 축소됩니다. 후방 후보도 제거하지 않습니다. 가까운 후방 휴게소가 먼 전방 편의시설보다 유용할 수 있고, 도로 접근 가능 여부는 직선 기하만으로 확정할 수 없기 때문입니다.

후보 선택 결과의 `directionContextAvailable`은 주행 컨텍스트만으로 방향을 계산할 수 있는지를 뜻합니다. `directionApplied`와 `directionAppliedCandidateCount`는 개수 제한까지 적용한 최종 후보 중 실제 방향 계산이 적용된 후보가 있는지와 그 수를 뜻합니다. 따라서 방향 컨텍스트가 유효해도 모든 후보가 현재 위치 1m 이내라면 `directionApplied=false`입니다.

`places.highway_direction`이 `UNKNOWN`이어도 후보 축소에 불이익을 주지 않습니다. 현재 한국도로공사 데이터는 원본 방향을 제공하지 않으므로 후보 위치의 기하학적 bearing을 사용합니다. 이 bearing은 도로망, 중앙분리대, 진출입로, 우회 비용을 반영하지 않는 직선 휴리스틱이며 Phase 6에서 실제 routing 결과로 검증해야 합니다.

정렬 순서는 `candidatePriorityScore DESC`, `distanceMeters ASC`, `typePriorityScore DESC`, `placeId ASC`입니다. 전체 정렬의 시간 복잡도는 `O(N log N)`, 후보 객체의 공간 복잡도는 `O(N)`이며 기본 `N` 상한은 100입니다.

주요 환경변수:

```dotenv
APP_CANDIDATE_SEARCH_RADIUS_METERS=20000.0
APP_CANDIDATE_SEARCH_LIMIT=100
APP_ROUTING_CANDIDATE_LIMIT=15
APP_CANDIDATE_DISTANCE_WEIGHT=30.0
APP_CANDIDATE_DIRECTION_WEIGHT=20.0
APP_CANDIDATE_MIN_BEARING_DISTANCE_METERS=1.0
APP_TYPE_SCORE_DROWSINESS_SHELTER=50.0
APP_TYPE_SCORE_REST_AREA=45.0
APP_TYPE_SCORE_PARKING=30.0
APP_TYPE_SCORE_CAFE=15.0
APP_TYPE_SCORE_CONVENIENCE_STORE=10.0
```

Java 설정 객체의 기본값은 설정 파일이 없는 단위 테스트와 직접 생성에서도 안전하게 동작하도록 유지하고, `application.yml`은 실행 환경의 명시적 계약과 환경변수 override를 제공하도록 같은 값을 선언합니다. 기본값을 변경할 때는 공용 테스트 fixture가 두 표현의 일치를 검증합니다.

## Phase 6-Fast 카카오모빌리티 Routing

Phase 6-Fast는 [카카오모빌리티 다중 목적지 길찾기 API](https://developers.kakaomobility.com/guide/navi-api/destinations)를 한 번 호출해 Phase 5 상위 후보 최대 5개의 자동차 도로 거리와 ETA를 계산합니다. `placeId`의 문자열을 목적지 `key`로 사용하고 응답 순서가 아니라 `routes[].key`로 후보를 결합합니다.

카카오 요청 좌표는 `x=longitude`, `y=latitude`입니다. 성공한 목적지는 `summary.distance`를 meter, `summary.duration`을 second로 보존합니다. `result_code != 0`, 응답 누락, summary 누락이나 음수 값은 해당 후보의 실패로 유지해 다른 성공 후보를 버리지 않습니다.

필요한 환경변수:

```dotenv
KAKAO_MOBILITY_REST_API_KEY=
KAKAO_MOBILITY_BASE_URL=https://apis-navi.kakaomobility.com
KAKAO_MOBILITY_CONNECT_TIMEOUT=3s
KAKAO_MOBILITY_READ_TIMEOUT=8s
KAKAO_MOBILITY_MAX_DESTINATIONS=5
KAKAO_MOBILITY_RADIUS_METERS=10000
KAKAO_MOBILITY_PRIORITY=TIME
```

실제 REST API 키는 Git 추적 파일에 저장하지 않습니다. 키가 없는 일반 서버는 정상 기동하며 Routing을 실제 호출할 때만 `MISSING_API_KEY`로 빠르게 실패합니다. connect/read timeout은 기본 3초/8초입니다. 400, 401·403, 429, 5xx, timeout, malformed JSON을 대표 오류로 구분하며 자동 retry는 하지 않습니다.

일반 다중 목적지 API의 공식 radius 상한은 10,000m입니다. 동일한 GPS와 Phase 5 상위 후보 5개로 수행한 live A/B에서 5,000m는 1개, 10,000m는 2개 경로가 성공해 기본값을 10,000m로 결정했습니다. Phase 5의 20km 공간 검색 반경과는 목적이 다르며 공식 상한을 넘는 20,000m를 Routing API에 요청하지 않습니다.

Phase 5는 후보 탐색을 위해 최대 20km 안의 장소를 순위화하지만, Routing은 카카오 설정의 `KAKAO_MOBILITY_RADIUS_METERS` 안에 있는 후보만 요청합니다. `CandidateRouteService`는 Phase 5 순서를 바꾸지 않은 채 `straightDistanceMeters <= radiusMeters`인 후보를 먼저 남기고, 그 결과에서 최대 5개를 선택합니다. 따라서 반경 밖 후보가 제한된 목적지 슬롯을 차지하지 않으며, 전부 반경 밖이면 외부 Routing 호출 없이 `NO_ROUTABLE_CANDIDATES` 정상 빈 결과를 반환합니다.

## Phase 7-Fast 공개 추천 API

현재 GPS 버퍼를 기준으로 Phase 3~6을 한 번에 연결하는 공개 API입니다.

```http
GET /api/v1/driving/recommendations
```

요청 body와 query parameter는 없습니다. PowerShell 호출 예:

```powershell
Invoke-RestMethod `
  -Method Get `
  -Uri "http://localhost:8080/api/v1/driving/recommendations"
```

응답 예:

```json
{
  "status": "READY",
  "generatedAt": "2026-07-30T05:00:00Z",
  "cached": true,
  "snapshotAgeMillis": 1500,
  "stale": false,
  "directionContextAvailable": true,
  "directionApplied": true,
  "searchedCandidateCount": 7,
  "preRoutingCandidateCount": 7,
  "routingRequestedCount": 5,
  "routingSuccessCount": 4,
  "routingFailureCount": 1,
  "recommendations": [
    {
      "rank": 1,
      "placeId": 1,
      "name": "서울만남(부산)휴게소",
      "category": "REST_AREA",
      "source": "KOREA_EXPRESSWAY",
      "latitude": 37.45994,
      "longitude": 127.04251,
      "straightDistanceMeters": 1250.4,
      "roadDistanceMeters": 3845,
      "etaSeconds": 682,
      "etaMinutes": 12,
      "directionBand": "FORWARD",
      "reasons": [
        "자동차로 약 12분 거리",
        "현재 진행 방향과 가까움",
        "한국도로공사 공식 휴게소"
      ]
    }
  ]
}
```

정상 상태는 `READY`, `NO_LOCATION`, `NO_CANDIDATES`, `NO_ROUTABLE_CANDIDATES` 네 가지입니다. 세 빈 결과 상태도 HTTP 200과 빈 `recommendations`를 반환합니다. 성공한 경로만 ETA, 도로 거리, Phase 5 우선순위, 직선거리, 장소 ID 순으로 정렬하며 `APP_RECOMMENDATION_MAX_RESULTS`로 최대 1~3개를 반환합니다. 기본값은 3입니다.

ETA는 원본 초와 올림한 분을 함께 제공합니다. 추천 이유는 자동차 ETA를 항상 포함하고, 실제 방향 점수가 적용된 전방 후보와 한국도로공사 장소에 각각 방향·공식 데이터 이유를 추가합니다. 목적지별 routing 실패는 제외하고 나머지 성공 결과를 유지합니다. 카카오 요청 전체가 실패하면 기존 공통 오류 계약으로 HTTP 503 `ROUTING_UNAVAILABLE`을 반환하며 Provider 상세 오류는 공개하지 않습니다.

필요 환경변수:

```dotenv
APP_RECOMMENDATION_MAX_RESULTS=3
KAKAO_MOBILITY_REST_API_KEY=
```

실제 API 키는 Git 추적 파일에 저장하지 않습니다. 기존 Phase 6의 URL, timeout, 목적지 상한과 radius 설정을 그대로 재사용합니다.

## 추천 결과 사전 계산

조회 지연에서 외부 Routing 왕복을 제거하기 위해 백그라운드가 추천을 미리 계산하고, 위 API는 그 결과 스냅샷만 읽습니다. 기본으로 켜져 있습니다.

```dotenv
APP_RECOMMENDATION_PREWARM_ENABLED=true
APP_RECOMMENDATION_PREWARM_INTERVAL=30s
APP_RECOMMENDATION_PREWARM_SNAPSHOT_MAX_AGE=35s
APP_RECOMMENDATION_PREWARM_RATE_LIMITED_BACKOFF=5m
APP_RECOMMENDATION_PREWARM_AUTH_FAILURE_BACKOFF=30m
```

- `INTERVAL`마다 추천을 계산해 스냅샷을 갱신합니다. 이전 계산이 끝난 뒤 다음 계산을 시작하므로 외부 호출이 중첩되지 않습니다.
- **`INTERVAL`이 외부 Routing 호출량을 그대로 결정합니다.** 조회 횟수와 무관하게 GPS 버퍼에 위치가 있는 동안 계속 계산하므로, 30초 주기는 시간당 약 120회입니다. 2초로 두면 약 1,800회가 됩니다(ADR-021).
- 30초 스냅샷의 위치 오차는 90km/h에서 약 750m, ETA 오차는 약 30초입니다. 수 km 거리 휴게소의 순위를 뒤집지 않는 수준입니다.
- 스냅샷은 GPS 버퍼와 같이 프로세스 메모리에만 있고 재시작하면 비어 있습니다. 비어 있는 상태의 첫 요청만 동기로 계산하고 그 결과를 스냅샷에 채웁니다.
- `NO_LOCATION` 스냅샷은 캐시하지 않습니다. 조회 시 스냅샷이 없는 것과 같이 취급해 동기로 계산합니다. 주행을 시작한 뒤 최대 한 주기 동안 위치 없음이 반환되는 것을 막기 위한 예외이며, 버퍼가 비어 있으면 이 계산도 외부 호출 없이 끝납니다.
- 방향 없이 계산된 스냅샷도 캐시하지 않습니다. 스냅샷의 `directionContextAvailable`이 거짓이고 지금은 방향을 쓸 수 있으면 동기로 재계산합니다. 좌표가 모이기 전에 계산된 방향 무시 결과가 최대 한 주기 동안 반환되는 것을 막습니다. 두 예외 모두 주행 시작 시 최대 1회씩만 발생합니다.
- `SNAPSHOT_MAX_AGE`를 넘긴 스냅샷은 동기 재계산 없이 그대로 반환하며 응답의 `stale`이 참이 됩니다. 갱신 여부는 클라이언트가 판단합니다. 이 값은 `INTERVAL`보다 짧을 수 없습니다.
- 사전 계산이 실패하면 직전 스냅샷을 유지합니다. 따라서 스냅샷이 한 번 채워진 뒤에는 Routing 장애가 503이 아니라 `stale=true`로 나타나고, 503 `ROUTING_UNAVAILABLE`은 스냅샷이 빈 상태의 최초 계산이 실패할 때만 발생합니다.
- **호출량 제한(429)과 인증 실패에는 backoff가 적용됩니다.** 각각 기본 5분·30분 동안 사전 계산을 건너뛰고, 성공하면 즉시 해제합니다. 두 값은 `INTERVAL`보다 짧을 수 없습니다. timeout이나 원격 서버 오류는 억제하지 않고 다음 주기에 재시도합니다.
- GPS 버퍼가 비어 있으면 `NO_LOCATION`으로 외부 호출 없이 끝나므로 주행하지 않는 동안 Routing 비용이 발생하지 않습니다.
- 응답의 `cached`는 스냅샷을 그대로 반환했는지, `snapshotAgeMillis`는 `generatedAt` 이후 경과 시간입니다. 즉석 계산이면 각각 `false`와 `0`입니다.
- `APP_RECOMMENDATION_PREWARM_ENABLED=false`로 두면 사전 계산 없이 요청마다 동기로 계산하는 이전 동작을 사용합니다.

### 개발용 주행 시뮬레이터

`scripts/dev/drive-sim.sh`는 좌표를 실시간 간격으로 연속 전송한 뒤 주행 상태와 추천을 한 번에 조회하는 개발 전용 스모크 스크립트입니다. GPS 버퍼가 READY 조건(유효 좌표 5개, 관찰 시간 4초)을 채워야 하므로 전송 직후에 조회합니다.

```bash
BASE=http://localhost:8080 bash scripts/dev/drive-sim.sh
LAT=36.28 LON=127.67 BEARING=180 bash scripts/dev/drive-sim.sh
```

시각 기준은 서버 응답의 `Date` 헤더에서 얻으므로 실행하는 기기의 시계가 틀어져 있어도 동작합니다. 시작 좌표는 반드시 실제 도로 위여야 합니다. 도로에서 먼 좌표는 주행 상태가 `READY`가 되어도 Routing이 출발지를 도로에 스냅하지 못해 후보가 전부 실패합니다.
