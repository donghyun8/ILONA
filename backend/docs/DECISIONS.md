# Backend 기술 결정 기록

## ADR-001. 백엔드 프로젝트 루트

- 상태: 승인
- 결정: 모노레포의 `backend/`를 Maven 백엔드 프로젝트 루트로 사용한다.
- 이유: 구현 가이드의 예시 구조는 단일 저장소 루트를 전제로 하지만, 현재 저장소는 `frontend`, `audio-server`, `edge`와 함께 사용하는 모노레포이며 작업 범위도 `backend/`로 제한되어 있다.
- 결과: 가이드의 `pom.xml`, `src`, `mvnw`, `docs`는 저장소 최상위가 아니라 `backend/` 바로 아래에 둔다.

## ADR-002. Spring Boot 4 기반

- 상태: 승인
- 결정: Spring Boot 4.0.7, MyBatis Spring Boot Starter 4.0.1, Java 릴리스 21을 사용한다.
- 이유: 프로젝트 생성 시점의 Spring Initializr가 Spring Boot 4.0 계열과 MyBatis 4.0 계열을 호환 조합으로 제공한다.
- 영향: Spring Boot 3 예제와 일부 starter 이름 및 패키지 경로가 다르므로 현재 POM과 공식 문서를 기준으로 구현한다.
- 후속 확인:
  - Phase 1에서 Spring Boot 4.0.7이 관리하는 Flyway 11.14.1과 PostgreSQL JDBC 42.7.11의 빌드 및 마이그레이션 동작을 확인했다.
  - Phase 4에서 Testcontainers/PostGIS 조합을 확인한다.
  - Phase 7에서 Spring Boot 4용 springdoc-openapi 버전을 확인한다.
- 원칙: 위 의존성은 해당 Phase가 시작되기 전에는 추가하지 않는다.

## ADR-003. Phase 0의 MyBatis와 데이터베이스

- 상태: Phase 1에서 종료
- 결정: Phase 0에는 MyBatis 의존성을 포함하지만 `DataSourceAutoConfiguration`은 제외한다.
- 이유: Phase 0 완료 조건인 독립 실행과 health 확인을 DB 없이 충족하면서, PostGIS와 Flyway는 가이드가 지정한 Phase 1에서 함께 구성하기 위함이다.
- 결과: Phase 1에서 환경변수 기반 PostgreSQL 연결과 Flyway를 추가하고 자동 설정 제외를 제거했다.

## ADR-004. 공통 오류 응답 계약

- 상태: 승인
- 계약:

```json
{
  "code": "ERROR_CODE",
  "message": "사용자에게 전달할 오류 설명",
  "details": {}
}
```

- `code`는 클라이언트가 분기할 안정적인 오류 코드다.
- `message`는 내부 예외 정보가 포함되지 않은 사용자용 설명이다.
- `details`는 오류 코드별 추가 정보가 들어가는 평면 객체다.
- Validation 오류는 필드명을 키로, 검증 메시지를 값으로 제공한다.
- 도메인 오류는 가이드 예시처럼 `collectedPointCount`, `requiredPointCount` 등의 도메인 키를 직접 제공한다.

## ADR-005. 권장 패키지의 순차 생성

- 상태: 승인
- 결정: `gps`, `place`, `recommendation`, `routing`, DB migration 등의 디렉터리는 담당 Phase에서 실제 파일이 생길 때 생성한다.
- 이유: 빈 디렉터리는 Git이 추적하지 않으며, 미래 Phase의 구조를 미리 고정하지 않고 가이드의 순차 구현 범위를 지키기 위함이다.

## ADR-006. 개발용 PostGIS와 비밀값

- 상태: 승인
- 결정: 개발 DB는 `postgis/postgis:17-3.5` 이미지와 named volume을 사용한다.
- DB 포트는 호스트에 publish하지 않고 Compose 내부 네트워크에서만 접근한다.
- DB 비밀번호는 Compose 변수의 필수값으로 선언하고 Git에서 제외되는 `backend/.env`에서 주입한다.
- `.env.example`에는 변수명과 비밀이 아닌 기본값만 기록하며 `DB_PASSWORD` 값은 비워 둔다.

## ADR-007. 개발 컨테이너의 빌드 산출물과 선택 기능

- 상태: 승인
- 호스트 소스는 `/workspace`에 bind mount하되 `/workspace/target`은 별도 named volume으로 덮어써 호스트와 컨테이너의 Maven 산출물을 격리한다.
- Spring Boot DevTools를 개발 runtime에 포함하고, 소스 변경 후 컨테이너에서 `./mvnw compile`을 실행해 재컴파일과 재시작을 수행한다.
- 원격 디버깅은 기본 Compose에서 공개하지 않고 `compose.debug.yml`을 함께 지정했을 때만 JDWP와 `5005` 포트를 활성화한다.
- 로컬 Maven 실행이 필요한 경우에만 `compose.local-db.yml`로 PostGIS를 `127.0.0.1`에 publish한다.

## ADR-008. Phase 1 이후 검증 및 배포 위험

- DataSource와 Flyway는 Compose 수동 검증으로 확인했다. 자동 DB 통합 테스트는 가이드에 따라 Testcontainers를 도입하는 Phase 4에서 추가한다.
- `CREATE EXTENSION postgis`는 개발 PostGIS 이미지에서는 이미 설치되어 있어 idempotent하게 건너뛸 수 있다.
- 관리형 DB에서는 확장 생성 권한이 제한될 수 있으므로 운영 DB 준비 절차에서 PostGIS 설치 여부와 권한을 확인해야 한다.
- 운영 이미지의 non-root 사용자와 컨테이너 자체 HEALTHCHECK는 운영 Compose를 구현하는 Phase 8에서 적용한다.
- `application-local.yml`의 health component 노출은 개발 프로필에만 유지하며 운영 프로필에는 적용하지 않는다.

## ADR-009. Phase 2 GPS 시간과 메모리 버퍼

- 상태: 승인
- GPS 요청의 `recordedAt`은 UTC offset을 필수로 표현하는 `OffsetDateTime`으로 수신한다.
- 도메인 모델에는 동일한 시점을 UTC `Instant`로 정규화해 저장한다. 서버 기본 타임존과 무관하게 비교할 수 있으며, 현재 API 응답은 측정 시각을 반환하지 않으므로 원본 offset을 별도로 보존하지 않는다.
- 위치 버퍼는 단일 애플리케이션 인스턴스의 단일 주행 세션을 위한 in-memory FIFO로 구현한다.
- 최대 크기는 `app.gps.buffer-size`, 최대 보관 시간은 `app.gps.max-age`로 설정한다. 개발 기본값은 가이드의 보관 정책에 맞춰 15개와 15초로 하며 `APP_GPS_BUFFER_SIZE`, `APP_GPS_MAX_AGE` 환경변수로 재정의할 수 있다.
- `ArrayDeque` 접근 전체를 하나의 `ReentrantLock`으로 보호하고, 조회 결과는 불변 복사본으로 반환한다.
- 최대 크기를 초과하거나 좌표가 최대 보관 시간을 지나면 제거하며 애플리케이션 재시작 시 버퍼는 초기화된다.
- 미래 측정 시각과 최대 보관 시간보다 오래된 측정 시각은 수신 단계에서 거부한다. (ADR-019에서 폐기)
- 현재 API 계약에 장치 또는 세션 식별자가 없으므로 임의 필드를 추가하지 않는다. 장치별·세션별 분리, 시간 역전·중복 정책, 세션 객체 만료는 식별 계약이 확정된 후 구현한다.
- 현재 요청에서 지정한 `/api/v1/driving/location`, `recordedAt`, `app.gps.*` 계약을 우선한다. 이는 가이드 예시의 `/api/v1/driving-sessions/{sessionId}/gps-points`, `measuredAt`, `gps.buffer.*`와 의도적으로 다르다.
- 성공 응답은 현재 요청의 `{success,data,error}` 형식을 사용하고, 오류는 Phase 0의 `{code,message,details}` 계약을 유지한다. 전 API 공통 성공·오류 envelope 도입 여부는 추천 API 계약을 정하는 Phase 7 전에 별도 결정한다.
- 거리, 속도, bearing, stationary 및 이상치 계산은 Phase 3에 남긴다.

## ADR-010. Phase 3 주행 상태 계산 정책

- 상태: ADR-011로 대체됨
- 이 절은 과거 결정 기록으로 보존한다. 현재 대표 속도, 최소 좌표 수, bearing, 정차 및 confidence 정책은 ADR-011을 따른다.
- 거리 계산은 지구 반지름 `6,371,000m`를 사용하는 Haversine 공식을 적용하고, 부동소수점 오차로 역삼각함수 입력 범위를 벗어나지 않도록 중간값을 `0..1`로 제한한다.
- 구간 속도는 `거리(m) / 측정 시각 차이(s)`로 계산하며 나노초 단위 시간 차이를 보존한다. 표시용 km/h는 m/s에 `3.6`을 곱한다.
- 대표 속도는 유효 구간들의 단순 평균이나 중앙값 대신 `전체 유효 거리 / 전체 유효 시간`으로 계산한다. 측정 간격이 서로 다를 때 각 구간을 실제 관측 시간만큼 반영하기 위한 선택이다.
- 대표 방향은 최소 이동 거리 이상인 가장 최근 유효 구간의 initial bearing을 `0 <= bearing < 360` 범위로 반환한다. 이동량이 작은 정지 노이즈에는 방향을 만들지 않으며 원형 평균은 도입하지 않는다.
- `accuracyMeters`가 없는 좌표는 사용하고, 설정된 최대 정확도 반경을 초과한 좌표는 계산에서 제외한다. 원본 좌표는 Phase 2 버퍼 정책대로 보관한다.
- 시간 차이가 0 이하이거나 최대 구간 시간을 초과한 구간, 설정된 최대 속도를 초과한 구간은 계산에서 제외한다. 단일 GPS 스파이크가 대표 속도를 왜곡하지 않도록 최대 속도 정책을 각 구간에 적용한다.
- 정차는 유효 관측점이 2개 이상이고 관측 시간이 양수일 때, 대표 속도가 속도 임계값 미만이면서 전체 이동 거리가 거리 임계값 미만인 경우로 판정한다.
- 계산 불가 상태는 예외나 임의의 0 대신 `calculable=false`, nullable 계산값, `NO_RECENT_POINTS`, `INSUFFICIENT_POINTS`, `ALL_POINTS_LOW_ACCURACY`, `NO_VALID_SEGMENTS` 사유로 표현한다.
- 품질 상태는 임의의 confidence 수치 대신 사용·제외 좌표 수와 제외 구간 수, 계산 불가 사유를 반환한다. confidence 점수는 실제 GPS 데이터로 보정할 기준이 생긴 뒤 별도 계약으로 도입한다.
- 주행 상태 계산은 요청마다 버퍼의 불변 스냅샷을 한 번만 읽는다. 이번 Phase는 기존 단일 세션 계약을 유지하며 DB 저장, 장소 검색, 경로 탐색, 추천은 구현하지 않는다.

## ADR-011. Phase 3 가이드 정렬 보완

- 상태: 승인. 이 결정은 ADR-010의 최소 좌표, 관찰 시간, 대표 속도, 대표 bearing, 최대 속도 및 confidence 결정을 대체한다.
- 가이드에 맞춰 유효 좌표가 5개 이상이고 최초·최신 유효 좌표의 관찰 시간이 4초 이상일 때만 주행 상태를 확정한다. 이전에는 2개 좌표와 양수 시간만으로 계산했으나 표본 부족으로 인한 오판을 막기 위해 `COLLECTING`과 `READY`를 명시적으로 구분한다.
- 대표 속도는 최대 속도 검증을 통과한 원본 인접 구간 속도의 중앙값을 사용한다. 일부 GPS 튐의 영향을 줄이기 위해 거리 합계÷시간 합계 정책을 대체한다.
- 자동차 최대 속도 기본값은 가이드의 시속 200km에 맞춘 `55.5556m/s`다.
- 대표 bearing은 원본 인접 구간 검증을 모두 통과한 최신 연속 체인의 최신 좌표에서 과거로 탐색해, 직선거리 20m 이상인 가장 가까운 좌표로 계산한다. 연속 체인 안에 20m 이상 관측 창이 없거나 정차 상태이면 `null`이다.
- 정차는 5개/4초 수집 조건을 만족한 뒤 중앙값 속도가 `1m/s` 미만이고 유효 구간 누적 거리가 `5m` 미만일 때만 확정한다.
- 원본 스냅샷의 인접 좌표 쌍만 후보 구간으로 인정한다. 중간의 저정확도 좌표를 제거한 뒤 앞뒤 좌표를 새 구간으로 연결하지 않는다.
- 좌표 회계는 `observedPointCount`, `validPointCount`, `usedPointCount`, `ignoredPointCount`로, 구간 회계는 `candidateSegmentCount`, `usedSegmentCount`, `ignoredSegmentCount`로 표현한다. `usedPointCount + ignoredPointCount = observedPointCount`, `usedSegmentCount + ignoredSegmentCount = candidateSegmentCount`를 보장한다.
- `READY` confidence는 다음 규칙으로 계산하고 `0..1`로 제한한다.
  - 유효 좌표 충족도 35%: `clamp(validPointCount / minValidPoints)`
  - 유효 구간 비율 30%: `usedSegmentCount / candidateSegmentCount`
  - 최신 좌표 신선도 20%: `clamp(1 - latestPointAge / bufferMaxAge)`
  - 상태 일관성 15%: 이동은 대표 bearing이 존재할 때 동일 유효 체인 안에서 20m 이상 변위를 확보한 관측 창 bearing들의 원형 resultant length, 정차는 `clamp(1 - totalDistance / stationaryDistanceThreshold)`
- `COLLECTING`에서는 근거가 부족한 `0.0`을 confidence로 노출하지 않고 `null`을 반환한다.
- 성공 envelope 공통화와 성공·오류 envelope 통합은 이번 보완 범위에서 제외한다. GPS 응답 DTO의 중복과 항상 null인 성공 응답의 `error` 필드는 Phase 7 추천 API 계약 확정 전 기술 부채로 유지한다.
- 이동 방향 표본은 각 연속 유효 체인의 모든 끝점에서 과거로 탐색해 직선거리 20m 이상을 처음 확보하는 가장 가까운 시작점과의 관측 창으로 만든다. 개별 원본 인접 구간이 20m 이상일 필요는 없으며, 저정확도 좌표나 잘못된 시각·최대 시간·최대 속도로 제외된 인접 구간을 가로질러 창을 만들지 않는다.
- 이동 상태에서 대표 bearing이 `null`이거나 방향 표본이 없으면 방향 일관성 점수는 0이다. 그 외에는 위 방향 표본들의 원형 resultant length를 사용한다. 미세 이동 방향을 신뢰 신호로 사용하지 않으며 Phase 5에서도 bearing이 `null`이면 방향 가중치를 적용하지 않는다.
- confidence의 freshness는 전체 관측 최신점이 아니라 정확도 기준을 통과한 최신 유효 좌표의 측정 시각을 기준으로 한다. 응답의 `latestRecordedAt`은 관측 현황을 나타내기 위해 전체 스냅샷의 최신 시각을 유지하므로 두 개념을 구분한다.
- READY에서 `pointCoverageScore = clamp(validPointCount / minValidPoints)`는 항상 1로 포화된다. 현재 항목은 최소 수집 조건 충족을 나타내는 게이트이며 5개 초과 좌표의 품질 향상을 표현하지 못한다. 실데이터 보정 시 유효 좌표 비율, 더 큰 목표 좌표 수, 관측 대비 유효 비율 또는 점진적 포화 함수를 검토한다.
- 중앙값 속도는 단일 GPS 속도 튐에 강하지만 구간별 시간 길이를 가중하지 않는다. 매우 짧은 구간이 많으면 그 잡음이 중앙값에 영향을 줄 수 있으며 수집 주기가 불규칙한 실데이터에서는 추가 보정이 필요할 수 있다. 이번 Phase에서는 시간 가중 중앙값을 도입하지 않는다.
- Java 설정 객체의 기본값은 YAML이 없는 바인딩에서도 안전하게 동작하기 위해 유지하고, `application.yml`의 동일 기본값은 실행 환경 계약을 제공하기 위해 유지한다. 이 중복은 의도적이며 테스트는 공용 fixture가 Java 기본 상수를 읽도록 해 별도 리터럴 중복을 제거한다.

## ADR-012. Phase 4 장소 공간 데이터와 검색 정책

- 상태: 승인
- 장소 좌표는 `geography(Point, 4326)`로 저장한다. `geometry` 평면 좌표보다 한국 전역의 지표면 거리를 일관되게 계산할 수 있고, `ST_DWithin`과 `ST_Distance`의 입력·출력을 meter로 직접 다룰 수 있기 때문이다.
- Java 조건과 결과는 `latitude, longitude` 순서로 표현하지만 PostGIS 점 생성은 `ST_MakePoint(longitude, latitude)` 순서를 사용한다. SRID는 4326으로 고정한다.
- 반경 후보 제한은 `ST_DWithin`으로 먼저 수행하고, 통과한 행에만 `ST_Distance`를 계산해 정렬한다. 전체 장소의 거리를 먼저 계산한 뒤 필터링하지 않는다.
- 공간 인덱스는 활성 장소 검색 조건과 일치하는 partial GiST 인덱스 `idx_places_active_geom`을 사용한다. 활성 여부는 낮은 선택도의 독립 인덱스로 만들지 않는다.
- 활성 장소의 유형 필터는 partial B-tree 인덱스 `idx_places_active_category`로 지원한다.
- 고속도로 노선과 방향 힌트는 아직 실제 연결성 판정이 아니지만, 향후 동일 노선·방향 조건을 함께 사용할 가능성에 대비해 활성·노선 값이 있는 행만 포함하는 복합 partial 인덱스를 둔다.
- 검색 결과는 `distance_meters ASC, id ASC`로 정렬한다. ID 보조 정렬은 동일 거리에서 결과 순서를 결정적으로 유지한다.
- 장소 유형은 Flyway 기준 데이터로 관리하며 `REST_AREA`, `DROWSINESS_SHELTER`, `PARKING`, `CAFE`, `CONVENIENCE_STORE`를 초기 코드로 사용한다. 검색에서는 장소와 장소 유형이 모두 활성인 행만 반환한다.
- `(source, external_place_id)`에 일반 UNIQUE 제약을 둔다. PostgreSQL의 NULL 비교 정책에 따라 `external_place_id`가 NULL인 행은 같은 source에 여러 건 존재할 수 있으며, 안정적인 외부 ID가 있는 수집 데이터만 중복 방지 대상이다.
- 운영 장소는 Flyway에 넣지 않는다. 통합 테스트 데이터는 `src/test/resources/sql`, 수동 개발 데이터는 `scripts/dev`에 분리한다.
- MyBatis SQL은 XML에 두고 모든 값은 `#{}`로 바인딩한다. 장소 유형 목록은 `<foreach>`를 사용하며 `${}` 문자열 치환은 사용하지 않는다.
- 반경 조건의 `MAX_RADIUS_METERS=100000`은 기본 검색 반경이 아니라 단일 공간 쿼리의 과도한 범위를 차단하는 100km 절대 안전 상한이다. Phase 7의 실제 검색은 장소 유형별 단계적 반경 정책을 사용하며, 이 상한은 운영 데이터 규모와 실행 계획 측정 결과에 따라 조정할 수 있다.
- 결과 조건의 `MAX_LIMIT=100`도 기본 후보 수가 아니라 과도한 객체 생성과 DB 결과 전송을 막고 Phase 5 후보 필터 이전의 메모리 사용량을 제한하는 절대 안전 상한이다. 실제 추천에서는 더 작은 후보 수를 사용하며 운영 데이터 분포에 따라 조정할 수 있다.
- GiST 실행 계획 통합 테스트는 소량 테스트 데이터에서 `enable_seqscan=off`를 사용해 `ST_DWithin` 조건이 `idx_places_active_geom`을 사용할 수 있는 쿼리 형태인지 검증한다. PostgreSQL 플래너의 실제 비용 기반 선택이나 운영 성능을 보장하는 테스트는 아니다. 운영에서는 실제 데이터 규모로 `EXPLAIN (ANALYZE, BUFFERS)`를 측정해야 한다.
- `Place`는 거리 계산과 무관한 기본 장소 도메인 모델이며 PostGIS 객체 대신 latitude와 longitude를 표현한다. 향후 단건 조회, 장소 등록·수집, 관리자 기능의 기준 모델로 사용한다.
- `NearbyPlace`는 `Place`와 같은 기본 장소 정보에 `distanceMeters`를 더한 반경 검색 전용 read projection이다. 공간 검색 결과를 MyBatis에서 효율적으로 매핑하기 위해 Phase 4에서는 별도 모델로 유지한다.
- 현재 Phase 4에는 `Place`를 사용하는 실제 기능 경로가 없다. Phase 5 후보 모델 설계 시 `NearbyPlace`가 `Place`를 조합하도록 변경할지 재검토하고, 두 모델의 공통 필드가 장기간 중복되지 않도록 관리한다. 사용되지 않는 CRUD나 `findById`는 이를 해소하기 위한 목적으로 미리 추가하지 않는다.
- Phase 4는 공간 반경 검색까지만 제공한다. 진행 방향 판정, 점수, 경로 API, ETA, 추천 및 공개 장소 Controller는 후속 Phase에 남긴다.

## ADR-013. Phase 4.5 한국도로공사 장소 수집

- 상태: 승인
- 한국도로공사 전용 DTO와 내부 적재 모델이 결합되지 않도록 `PlaceDataProvider` 경계와 `koreaexpressway` 구현을 분리한다.
- 공식 데이터포털의 `한국도로공사_고속도로 출입시설 위치정보`가 연결하는 OpenOASIS API ID 0122와 공식 활용 가이드를 기준으로 `휴게소 위치 조회`를 선택했다. 이 API는 공식 시설 코드, 휴게소명, 노선 코드·명, WGS84 경도·위도를 함께 제공해 Phase 4 스키마에 안정적으로 적재할 수 있다.
- 호출 경로는 공식 명세의 `/openapi/locationinfo/locationinfoRest`, method는 GET, 필수 query는 `key`, `type=json`, 페이지 query는 실제 응답으로 확인한 `pageNo`, `numOfRows`를 사용한다. 인증 query를 포함한 전체 URL은 로그와 예외에 남기지 않는다.
- 인증키는 `KOREA_EXPRESSWAY_API_KEY` 환경변수로만 받는다. 기본값은 빈 문자열이며 키가 없는 일반 서버 기동은 성공하고 외부 호출을 하지 않는다. 명시적 sync 요청에는 `KOREA_EXPRESSWAY_SYNC_ENABLED=true`와 API 키가 모두 필요하다.
- 동기 HTTP 호출만 필요하므로 Spring MVC 스택과 맞는 `RestClient`를 사용한다. connect/read timeout은 각각 3초/10초 기본값이며 환경변수로 재정의한다.
- HTTP 상태와 응답 내부 `code`를 모두 검증한다. 인증, 호출 제한, 잘못된 요청, 원격 서버, 빈 응답, 비정상 응답, 페이지 상한을 구조화된 오류 유형으로 구분한다.
- 네트워크 일시 오류, HTTP 429, 5xx만 최초 호출 뒤 최대 2회 재시도한다. exponential backoff를 사용하고 429의 `Retry-After`는 최대 30초 범위에서 존중한다. 400·401·403과 API 내부 영구 오류는 재시도하지 않는다.
- 공식 총 건수 `count`, 총 페이지 수 `pageSize`, 현재 페이지 `pageNo`, 빈 목록, 누적 수집 수를 함께 사용해 종료한다. 공급자가 요청 `numOfRows`보다 적은 행을 반환해도 공식 총 페이지가 남아 있으면 계속 수집한다. 동일 페이지 내용 반복과 `max-pages` 초과는 실패한다.
- `source`는 `KOREA_EXPRESSWAY`, `external_place_id`는 공식 `serviceAreaCode`를 사용한다. 공식 ID가 없으면 합성 ID를 만들지 않고 제외한다.
- 선택 API 자체가 휴게소 전용이므로 이 Provider의 정상 데이터는 `REST_AREA`로 직접 매핑한다. 이름이나 응답에 없는 유형을 추론하지 않으며 카페·편의점을 독립 장소로 만들지 않는다. 졸음쉼터와 주차 시설은 각 공식 데이터셋의 명시적 필드를 해석하는 별도 Provider로 구현한다.
- 선택 API에는 방향 필드가 없다. 휴게소명의 괄호 속 목적지를 UP/DOWN으로 추측하지 않고 `highway_direction`과 `road_side_hint`를 `UNKNOWN`으로 저장한다. 따라서 이 Provider에서 `unknownCategoryCount`와 `unsupportedDirectionCount`가 0인 것은 endpoint 계약에 따른 결과이지 외부 유형·방향 품질을 측정한 결과가 아니다.
- `xValue`는 longitude, `yValue`는 latitude로 해석하고 유한한 WGS84 범위와 `(0,0)` 금지를 검증한다. PostGIS 저장은 `ST_MakePoint(longitude, latitude)` 순서를 유지한다.
- MyBatis multi-row insert를 기본 200건 chunk로 수행하며 `(source, external_place_id)` 충돌 시 실제 값이 달라진 행만 갱신한다. insert/update/unchanged를 `RETURNING` 결과로 구분한다.
- 동기화는 upsert-only다. 원격 응답 누락이나 부분 장애가 기존 장소 삭제·truncate·비활성화로 이어지지 않는다.
- 일반 서버 기동과 일회성 sync 진입점을 분리한다. `--sync-korea-expressway`가 없으면 기존 Spring Boot 서버를 그대로 기동하고, option이 있으면 web server와 DevTools restart를 사용하지 않는 `PlaceSyncCliLauncher`가 context를 열어 한 번 실행한 뒤 닫는다. enable 환경변수와 API key도 함께 요구하며 `--dry-run`은 수집·정규화 통계까지만 수행하고 DB writer를 호출하지 않는다.
- 일회성 sync의 공식 실행물은 DevTools가 제외된 executable JAR `target/restplace.jar`다. `spring-boot:run`은 DevTools의 `restartedMain` 때문에 runner 실패를 호출 프로세스의 non-zero exit code로 전달하지 않을 수 있어 개발 서버 용도로만 사용한다. sync 성공은 exit 0, API key·설정·외부 API·DB 적재·내부 실패는 안전한 단계명만 기록하고 exit 1로 종료한다. 일반 서버 경로에서는 `System.exit`를 호출하지 않는다.
- `PlaceSyncService`는 단일 구현체가 아니라 `PlaceDataProviderRegistry`에서 provider code로 구현체를 선택한다. registry는 여러 Provider bean을 허용하고 빈 code, 중복 code, 알 수 없는 code를 명시적으로 거부한다. 현재 batch size는 한국도로공사 설정에 있으므로 다른 Provider가 추가될 때 provider별 write policy 분리가 필요하다.
- HTTP 구현은 추가 비동기 client 의존성 없이 JDK `HttpURLConnection` 기반 connect/read timeout을 적용할 수 있는 `SimpleClientHttpRequestFactory`와 동기 `RestClient`를 사용한다. 실제 소켓 테스트로 timeout·retry·응답 Content-Type을 검증한다.
- 응답 본문은 JSON 호환 Content-Type일 때만 역직렬화한다. live 응답은 `application/json; charset=utf-8`이었으며 JSON처럼 보이는 본문을 `text/plain`으로 반환하면 `MALFORMED_RESPONSE`로 거부한다. 이는 공급자 Content-Type 계약 위반을 조용히 허용하지 않는 선택이며 실제 공급자 사양이 바뀌면 명시적으로 재검토한다.
- `serviceAreaCode`는 live 203건 모두에 존재한 시설 코드여서 `(source, external_place_id)`의 외부 ID로 사용하고 `routeNo`는 `highway_route_no`로 저장한다. `unitName`과 `xValue`·`yValue`는 이름과 좌표에 사용한다. `routeName`은 스키마가 노선 번호를 기준으로 하므로 중복 표시 메타데이터로 저장하지 않고, `unitCode`와 `stdRestCd`는 공식 응답 계약 보존과 향후 대사·join 검토를 위해 DTO로 파싱하되 현재 식별자로 사용하지 않는다.
- live 호출은 Maven 자동 테스트에서 분리한다. 자동 테스트는 로컬 mock HTTP와 PostGIS Testcontainers로 client, pagination, normalization, batch upsert, 멱등성 및 Phase 4 반경 검색을 재현한다.
- 스케줄러, 분산 실행 잠금, 원본 방향 보존, `last_seen`, 삭제·비활성화 정책은 이번 Phase에서 도입하지 않는다. 동시에 둘 이상 실행하면 유일 제약은 중복 행을 막지만 외부 호출과 DB 쓰기는 중복되므로 운영 자동화 전에 advisory lock 또는 분산 lock이 필요하다.
- 검증으로 적재한 `KOREA_EXPRESSWAY` 데이터는 Phase 5에서 재사용할 수 있도록 `restplace-dev_postgis-data` named volume에 유지한다. 일반 종료에는 `docker compose down`만 사용하며 `down -v`는 개발 DB를 의도적으로 초기화할 때만 사용한다.

## ADR-014. Phase 5 Routing 전 후보 축소 정책

- 상태: 승인
- Phase 5의 점수는 최종 추천 점수가 아니라 Phase 6의 실제 routing 호출 대상을 줄이는 사전 휴리스틱이다. PostGIS 반경 검색 결과 최대 100개를 메모리에서 평가하고 최대 15개만 routing 단계로 전달한다.
- GPS 버퍼를 두 번 조회해 최신 위치와 주행 상태가 서로 다른 시점의 좌표를 보게 하지 않는다. `DrivingStateService.currentContext()`가 하나의 immutable snapshot에서 최신 유효 위치와 주행 상태를 함께 산출한다.
- 후보 방향은 현재 위치에서 후보 위치까지의 initial bearing과 현재 주행 bearing의 최소 각도 차이로 계산한다. 각도 차이는 `min(abs(a-b), 360-abs(a-b))`로 `0..180도`에 정규화한다.
- 방향 band는 `0..60도 FORWARD`, `60도 초과..120도 SIDE`, `120도 초과..180도 REAR`로 분류한다. band는 관측·설명용이며 방향 점수는 경계에서 불연속적으로 바뀌지 않도록 `directionWeight * cos(angleDifference) * clamp(confidence, 0, 1)`을 사용한다.
- 주행 상태가 `READY`가 아니거나 정차 중이거나 대표 bearing 또는 confidence가 없으면 방향 band는 `UNKNOWN`, 방향 기여도는 0이다. confidence가 0이면 부동소수점 음의 0을 만들지 않고 정확히 0을 반환한다.
- 후보가 현재 위치와 1m 이내이면 미세 좌표 오차로 임의 방향을 만들지 않고 `UNKNOWN`, 방향 기여도 0으로 처리한다. 이 임계값은 환경변수로 조정할 수 있다.
- 후방 후보는 삭제하지 않는다. 방향은 유형·거리와 함께 연속 점수에만 반영한다. 가까운 후방 후보를 강제로 제거하면 실제 진입 가능한 장소나 유일한 긴급 휴식 후보를 잃을 수 있다.
- 유형 우선순위 기본값은 `DROWSINESS_SHELTER 50`, `REST_AREA 45`, `PARKING 30`, `CAFE 15`, `CONVENIENCE_STORE 10`이다. 현재 장소 유형 enum에는 `GAS_STATION`이 없으므로 가이드 예시의 주유소 점수는 임의로 추가하지 않는다.
- 거리 기여도는 `distanceWeight * (1 - min(distance/searchRadius, 1))`이며 음수 또는 비유한 거리와 잘못된 설정은 거부한다.
- 사전 점수는 `typePriorityScore + distanceContribution + directionContribution`이다. 점수 내림차순, 거리 오름차순, 유형 점수 내림차순, 장소 ID 오름차순으로 정렬해 같은 입력에 항상 같은 결과를 보장한다.
- 한국도로공사 데이터의 `highway_direction`과 `road_side_hint`가 `UNKNOWN`인 사실은 감점 근거로 사용하지 않는다. 장소 좌표의 직선 방위각은 도로망, 중앙분리대, 진출입로, 실제 우회 거리와 시간을 보장하지 않으며 접근 가능성과 ETA는 Phase 6 routing 결과로 판단한다.
- 반경 검색은 Phase 4의 `NearbyPlaceSearchService`를 한 번만 호출한다. 전체 정렬은 최대 100개에 대해 `O(N log N)` 시간과 `O(N)` 후보 메모리를 사용하며 이 규모에서는 단순성과 결정 가능성을 우선한다.
- 설정 기본값은 Java 객체가 YAML 없이 직접 생성될 때도 유효하도록 Java 상수에 두고, `application.yml`에는 실행 계약과 환경변수 override를 위해 같은 값을 명시한다. 공용 test fixture가 두 표현의 불일치를 감지한다.
- `type-scores`는 전체 맵 교체가 아니라 Java 기본 점수에 대한 부분 override다. 설정에 없는 `PlaceCategory`는 기본 점수를 유지하고, merge된 최종 값의 null·NaN·Infinity·음수를 거부한다.
- 결과의 `directionContextAvailable`은 주행 컨텍스트의 방향 사용 가능성을, `directionApplied`는 최종 선택 후보 중 하나 이상에 실제 방향 계산이 적용됐는지를 뜻한다. `directionAppliedCandidateCount`는 최종 선택 후보의 `directionApplied=true` 개수와 항상 같고, 결과 boolean은 이 개수가 0보다 큰지에서 파생한다.
- Phase 5에는 Controller, 추천 응답 계약, 외부 routing client, ETA·우회시간, 최종 추천 순위, 신규 migration을 추가하지 않는다.

## ADR-015. Phase 6-Fast 카카오모빌리티 다중 목적지 Routing

- 상태: 승인
- Fast-Track 최초 초안에서는 카카오모빌리티 일반 다중 목적지 길찾기 `POST /v1/destinations/directions` 하나만 사용한다. 한 출발지에서 여러 목적지의 거리·ETA 요약을 한 요청으로 받을 수 있어 후보별 개별 호출보다 호출 수와 구현 복잡도가 작다.
- 내부 경계는 `RouteCalculationPort` 하나만 두고 구현 Bean은 `KakaoMobilityRouteAdapter` 하나다. Provider Registry와 다중 Provider는 Post-MVP로 연기한다.
- Phase 5가 최대 15개를 반환해도 Phase 6-Fast는 선두 최대 5개만 전달한다. 공식 API 한도보다 의도적으로 작은 상한이며 Phase 7 최초 추천 3개를 만들기 위한 비용 제한이다.
- 요청 `priority` 기본값은 `TIME`, `radius`는 5,000m다. 이 5,000m 기본값 결정은 ADR-017로 대체되었으며 현재 기본값은 10,000m다. 공식 최대 반경 10,000m와 Fast-Track 목적지 상한 5개를 설정 검증으로 고정한다.
- 카카오 좌표는 `x=longitude`, `y=latitude`다. 목적지 `key`는 `placeId`의 문자열 표현이며 요청·응답 순서를 가정하지 않고 `routes[].key`로 결합한다.
- `result_code=0`이고 non-negative summary가 있는 목적지만 성공이다. `distance`는 meter, `duration`은 second로 변환 없이 보존한다.
- 목적지별 경로 없음, 응답 누락, summary 오류는 해당 후보의 `NO_ROUTE` 또는 `FAILED`로 유지하고 다른 성공 후보를 보존한다. key 누락·중복, result code 누락, 전체 routes 누락은 malformed 응답으로 처리한다. 알 수 없는 응답 key는 무시한다.
- 전체 HTTP 실패는 `MISSING_API_KEY`, `AUTHENTICATION_FAILED`, `RATE_LIMITED`, `REMOTE_SERVER_ERROR`, `TIMEOUT`, `MALFORMED_RESPONSE`, `INVALID_REQUEST`로 구분한다. 예외와 설정 `toString`에 API 키를 포함하지 않는다.
- connect/read timeout 기본값은 3초/8초다. 중복 호출 방지와 Fast-Track 단순성을 위해 자동 retry, 병렬 호출, Circuit Breaker, Rate Limiter, Cache를 도입하지 않는다.
- ETA 기반 최종 정렬, 상위 3개 결정, 추천 이유, 공개 Controller는 Phase 7-Fast로 연기한다.

## ADR-016. Phase 7-Fast 공개 추천 API

- 상태: 승인
- `GET /api/v1/driving/recommendations`는 `DrivingRecommendationService`에서 Phase 3 현재 주행 컨텍스트, Phase 5 후보 선택, Phase 6 routing을 순서대로 연결한다. Controller는 서비스 호출과 HTTP 응답 변환만 담당한다.
- 추천 요청 하나에서 `DrivingStateService.currentContext()`를 한 번만 호출한다. `CandidateSelectionService.selectCandidates(CurrentDrivingContext)` 오버로드와 `CandidateRouteService`에 동일한 immutable 컨텍스트를 전달해 GPS 버퍼 snapshot을 한 번만 읽는다.
- 최종 복합 점수는 만들지 않는다. routing 성공 후보만 ETA 초 오름차순, 도로 거리 오름차순, Phase 5 후보 우선순위 내림차순, 직선거리 오름차순, 장소 ID 오름차순으로 결정적으로 정렬한다.
- 반환 상한은 `app.recommendation.max-results`로 설정하며 Fast-Track 기본값과 절대 상한은 3이다. ETA 분은 초를 60으로 나눈 값을 올림하고 0초만 0분으로 유지한다.
- 목적지별 `NO_ROUTE`와 `FAILED`는 해당 후보만 제외한다. 성공 후보가 하나라도 있으면 `READY`, 모두 실패하면 정상 빈 결과인 `NO_ROUTABLE_CANDIDATES`를 HTTP 200으로 반환한다.
- `NO_LOCATION`과 `NO_CANDIDATES`도 오류가 아닌 정상 빈 결과로 HTTP 200을 반환하며 routing을 호출하지 않는다.
- 카카오 요청 전체의 구조화된 `KakaoRoutingException`은 공개 `ROUTING_UNAVAILABLE`로 변환해 HTTP 503으로 반환한다. 사용자 응답에는 Provider 오류 유형, 원문, API 키와 Authorization을 포함하지 않고 내부 로그에는 오류 유형만 기록한다.
- 추천 이유는 최대 3개 규칙 문자열이다. 자동차 ETA는 항상 포함하고, 실제 방향 점수가 적용된 `FORWARD` 후보와 `KOREA_EXPRESSWAY` 장소에만 각각 방향·공식 데이터 이유를 추가한다.
- `ResourceAccessException`은 timeout 외 네트워크 장애도 포함할 수 있다. Phase 6의 현재 분류를 유지하고 세밀한 네트워크 원인 분리는 Post-MVP로 연기한다.
- 다중 Provider, 재시도, Circuit Breaker, Cache, 고급 점수, 다국어 이유, 운영 관측성은 Fast-Track 범위 밖이다.

## ADR-017. Phase 7 배포 전 Routing radius 안정화

- 상태: 승인
- 카카오모빌리티 일반 다중 목적지 API의 공식 `radius` 최대값은 10,000m다. 제휴 API가 아닌 현재 `/v1/destinations/directions`에는 이 상한을 적용하며 20,000m를 요청하지 않는다.
- 동일 GPS 5개, 동일 현재 위치, 동일 Phase 5 후보 순서, 최대 목적지 5개, `priority=TIME`으로 5,000m와 10,000m를 live 비교했다.
- 5,000m에서는 5개 중 서울만남(부산)휴게소 1개만 성공했다. 10,000m에서는 의왕(일산)휴게소가 추가 성공해 성공 후보가 2개로 증가했다. 따라서 ADR-015의 5,000m 기본값 결정을 대체하고 기본값을 10,000m로 변경한다.
- 현재 A/B 표본의 성공과 실패는 직선거리가 각 요청 radius 이내인지 여부와 일치한다. Fast-Track에서는 Phase 5 순서를 유지하면서 `straightDistanceMeters <= radiusMeters` 후보만 남긴 뒤 최대 목적지 수를 적용해, 반경 밖 후보가 Routing 슬롯을 차지하지 않게 한다. 필터 결과가 비면 외부 호출 없이 `NO_ROUTABLE_CANDIDATES`로 처리한다.
- 이 표본만으로 반대편 차로, 진입점 보정 또는 실제 경로 부재 가능성을 부정하지 않는다. 후보별 호출, 자동 반경 확대, 재시도, Provider 교체는 이번 안정화에서 도입하지 않는다.
- 현재 `CandidateRouteService`가 카카오 설정의 radius와 목적지 상한을 직접 사용한다. 다중 Routing Provider를 도입할 때 이 사전 필터를 provider-neutral 정책으로 분리한다.
- GPS API 성공 envelope, 추천 API flat 응답, 공통 오류 응답의 통합은 최초 EC2 기능 초안 이후 결정한다.
- 현재 `DrivingRecommendationService`의 카카오 전용 예외 결합은 유지하고, 다중 Routing Provider 도입 전에 provider-neutral routing exception으로 변경한다.

## ADR-018. Phase 8A-Fast 단일 EC2 수동 배포

- 상태: 승인
- Fast-Track 기능 검증을 위해 Spring Boot app과 PostgreSQL/PostGIS를 한 Ubuntu EC2의 Docker Compose로 배포한다. AWS 리소스 생성과 설정은 사용자가 직접 수행하고 저장소에는 재현 가능한 초안만 둔다.
- EC2에서 저장소 source를 clone 또는 pull하고 기존 multi-stage `Dockerfile`로 Java 21 executable JAR를 build한다. Registry push, Buildpacks, Jib, 멀티 아키텍처 build는 도입하지 않는다.
- app만 `${APP_PORT:-8080}:8080`으로 publish하고 PostGIS 5432는 Compose 내부 네트워크에만 노출한다. 보안 그룹은 SSH 22와 app 8080을 사용자 또는 팀의 공인 IP/32로 제한한다.
- PostGIS 데이터는 `postgis-data` named volume에 보존한다. 일반 `docker compose down`은 container와 network만 제거하고, `down -v`는 DB와 장소 데이터를 삭제하는 의도적 초기화에만 사용한다.
- 한국도로공사 장소 동기화는 일반 app 기동에서 자동 실행하지 않는다. `place-sync` profile의 one-shot service가 기존 executable JAR CLI를 명시적으로 실행하며 성공 0, 실패 non-zero 종료 코드를 사용한다.
- Actuator는 기존 `health` endpoint만 노출하고 EC2 Compose에서는 component 상태만 표시해 DB `UP`을 검증한다. 민감한 `env`, `configprops`, `beans`, dump, logger endpoint는 공개하지 않는다.
- 비밀값은 ignored `backend/.env`에서만 주입하고 추적 가능한 `.env.ec2.example`에는 placeholder만 둔다. 배포·검증 스크립트는 값이 아닌 configured 여부만 출력한다.
- source build 공간과 app·PostGIS 동시 실행을 고려해 RAM 2GB 이상, 디스크 여유 10GB 이상을 권장하되 절대 요구사항으로 고정하지 않는다. app JVM은 `MaxRAMPercentage=70`의 단순 상한만 환경변수 예시로 제공하고 복잡한 튜닝은 하지 않는다.
- Nginx, HTTPS, 도메인, CI/CD, Registry, RDS, Load Balancer, Auto Scaling, 자동 백업·롤백과 운영 모니터링은 Post-MVP로 연기한다. HTTPS가 없는 8080 초안은 제한된 팀 기능 검증용이며 일반 사용자에게 공개하지 않는다.

## ADR-019. GPS 기준 시각을 서버 수신 시각으로 변경

- 상태: 승인
- ADR-009의 "미래 측정 시각과 최대 보관 시간보다 오래된 측정 시각은 수신 단계에서 거부한다"를 폐기한다.
- 엣지 장치인 Jetson Orin에는 RTC 배터리가 없어 부팅 후 NTP 동기화 전까지 절대 시각을 신뢰할 수 없다. 장치 시각을 검증 기준으로 쓰면 시계가 틀어진 동안 모든 좌표가 400으로 거부되고 버퍼가 즉시 비워져 API 전체가 사용 불가가 된다.
- 좌표의 기준 시각은 서버 수신 시각으로 결정한다. `GpsLocation.recordedAt`에는 `Clock`으로 얻은 서버 시각을 저장하며, 버퍼 만료와 주행 상태 계산은 모두 이 값을 사용한다.
- 요청의 시각 필드는 `deviceRecordedAt`으로 이름을 바꾸고 선택값으로 만든다. 기존 엣지 클라이언트 호환을 위해 `@JsonAlias("recordedAt")`으로 이전 이름도 계속 받는다.
- 장치 시각은 저장하지 않고 진단에만 쓴다. 응답의 `deviceClockSkewSeconds`는 `장치 시각 - 서버 시각`이며, 절댓값이 5초를 넘으면 서버 로그에 경고를 남겨 엣지의 NTP 동기화 이상을 관측할 수 있게 한다.
- 시각 때문에 좌표를 거부하지 않으므로 `InvalidGpsRecordedAtException`과 `INVALID_RECORDED_AT` 오류 코드를 제거한다. 좌표 범위와 JSON 파싱 검증은 그대로 유지한다.
- 알려진 한계: 서버 수신 시각은 네트워크 지연 흔들림을 그대로 시간 오차로 받는다. 좌표가 burst로 도착하면 구간 시간이 실제보다 짧게 계산되어 이상치 필터가 해당 구간을 버릴 수 있다. 중앙값 속도와 15개 버퍼가 이를 상당 부분 흡수하므로 MVP에서는 수용한다.
- 대안으로 검토한 "장치 시각의 상대 간격을 서버 시각에 anchor하는 방식"은 구간 정확도가 더 높지만 장치별 상태와 NTP 동기화 시 발생하는 시각 도약 감지가 필요하다. 실주행 로그로 흔들림 크기를 측정한 뒤 필요하면 도입한다.

## ADR-020. 추천 결과 사전 계산과 스냅샷 조회

- 상태: 승인
- 공개 추천 API의 조회 지연에서 외부 Routing 왕복을 제거한다. 백그라운드가 고정 주기로 추천을 미리 계산해 스냅샷에 보관하고, `GET /api/v1/driving/recommendations`는 그 스냅샷만 읽는다.
- 사전 계산 주기는 `app.recommendation.prewarm.interval`의 `fixedDelay`다. 기본값은 최초 2초였고 ADR-021에서 30초로 바꿨다. 이전 계산이 끝난 뒤 다음 계산을 시작하므로 외부 API가 느려져도 호출이 중첩되지 않는다.
- 스냅샷은 `AtomicReference` 1슬롯이며 GPS 버퍼와 같이 프로세스 메모리에만 존재한다. 재시작하면 비어 있는 상태로 시작한다. 현재 단일 주행 세션 전제이므로 슬롯도 하나이며, 사용자·세션별 분리는 Post-MVP로 연기한다.
- 스냅샷이 아직 없으면 최초 1회만 조회 경로에서 동기 계산을 수행하고 그 결과도 스냅샷에 채운다. 기동 직후 첫 요청이 빈 결과를 받지 않게 하는 것이 목적이다.
- 신선도 상한 `snapshot-max-age`(ADR-021 이후 기본 35초)를 넘긴 스냅샷도 동기 재계산 없이 그대로 반환하고 `stale`만 참으로 표시한다. 외부 Routing이 느려진 상황에서 조회까지 같이 느려지는 것을 막는 것이 사전 계산의 목적이므로, 오래된 값을 갱신하려고 조회를 블로킹하지 않는다. 갱신 여부 판단은 클라이언트에 맡긴다.
- `snapshot-max-age`는 `interval`보다 짧을 수 없다. 짧으면 정상 주기로 갱신된 스냅샷이 항상 `stale`로 보고되기 때문이다. 두 값은 모두 양수여야 한다.
- 응답에 `cached`, `snapshotAgeMillis`, `stale` 세 필드를 추가한다. `generatedAt`은 계산 시각을 유지하므로 응답 시각과 다를 수 있다.
- 사전 계산이 실패하면 스냅샷을 덮어쓰지 않고 직전 값을 남긴다. `RoutingUnavailableException`은 예상 가능한 외부 일시 장애로 보고 경고만 남기고, 그 외 `RuntimeException`은 스택 트레이스와 함께 경고로 남긴다. 스케줄러는 어떤 경우에도 예외를 밖으로 던지지 않는다.
- 계약 변화: 스냅샷이 한 번이라도 채워진 뒤에는 Routing 장애가 조회 경로에서 503 `ROUTING_UNAVAILABLE`로 나타나지 않고, 직전 결과가 `stale`로 반환된다. 503은 스냅샷이 비어 있는 상태의 최초 동기 계산이 실패할 때만 발생한다.
- GPS 버퍼가 비어 있으면 추천 서비스가 외부 호출 없이 `NO_LOCATION`을 반환하므로, 주행하지 않는 동안 주기적 Routing 비용은 발생하지 않는다.
- `app.recommendation.prewarm.enabled=false`면 스케줄러 bean을 등록하지 않고 조회마다 기존 동기 계산 경로를 사용한다. 기존 동작으로 되돌릴 수 있는 경로를 남긴다.
- 알려진 한계: 응답은 최대 `interval`만큼 과거의 계산 결과이며, 그 사이 차량이 이동한 거리만큼 스냅샷의 기준 위치가 현재 위치와 어긋난다. 90km/h에서 2초는 약 50m, 30초는 약 750m다. ADR-021에서 이 오차를 수용하고 주기를 늘렸다.
- 캐시 무효화, 위치 변화량 기반 조건부 재계산, 다중 세션 스냅샷, ETag·`Cache-Control` 같은 HTTP 캐시 계약은 도입하지 않는다.

## ADR-021. 사전 계산 주기 완화와 Routing 실패 backoff

- 상태: 승인
- ADR-020의 기본 주기 2초와 신선도 상한 10초를 각각 **30초와 35초**로 바꾼다. 기본 backoff 설정 두 개를 추가한다.
- 근거: 사전 계산은 조회 횟수와 무관하게 GPS 버퍼에 위치가 있는 동안 계속 돈다. 2초 주기는 시간당 약 1,800회, 30초 주기는 약 120회다. 조회 지연을 없애려고 도입한 기능이 외부 API 사용량을 시간에 비례해 태우는 구조였다.
- 30초 스냅샷의 위치 오차는 90km/h에서 약 750m, ETA 오차는 약 30초다. 수 km 거리의 휴게소를 고르는 판단에서는 순위를 뒤집지 않으므로 수용한다. 조회 지연은 여전히 메모리 조회 수준이다.
- `snapshot-max-age`는 주기보다 5초 큰 35초로 둔다. 정상 갱신된 스냅샷이 `stale`로 보고되지 않으면서, 한 주기를 통째로 놓치면 곧 드러나는 값이다.
- **`NO_LOCATION` 스냅샷은 캐시하지 않는다.** 조회 시점에 스냅샷이 `NO_LOCATION`이면 스냅샷이 없는 것과 같이 취급해 동기로 계산하고 그 결과를 채운다. 주기가 30초로 늘어나면서, 주행을 시작한 뒤 최대 한 주기 동안 위치가 있는데도 위치 없음을 반환하는 문제가 생기기 때문이다. 버퍼가 비어 있으면 이 계산도 외부 호출 없이 끝나므로 정차 중 조회 비용은 늘지 않는다. 주행 시작 시 추가 외부 호출은 최대 1회다.
- **방향 없이 계산된 스냅샷도 캐시하지 않는다.** 좌표가 최소 개수와 관찰 시간을 채우기 전에 계산된 스냅샷은 진행 방향을 반영하지 않아 반대 차로 장소가 섞일 수 있다. 스냅샷의 `directionContextAvailable`이 거짓이고 지금은 방향을 쓸 수 있으면 동기로 재계산한다. 판단은 GPS 버퍼만 읽어 외부 호출이 없고, 추가 외부 호출은 주행 시작 시 최대 1회다. 이 예외가 없으면 방향 무시 결과가 최대 한 주기(30초) 동안 그대로 나간다.
- 위 두 예외는 조회 경로가 외부 호출을 하지 않는다는 원칙의 의도된 구멍이다. 스냅샷을 그대로 쓰면 지금보다 나쁜 답이 되는 경우로 한정하고, 그 결과를 스냅샷에 채워 이어지는 조회는 다시 메모리만 읽게 한다.
- **호출량 제한과 인증 실패에는 backoff를 적용한다.** `RATE_LIMITED`는 기본 5분, `AUTHENTICATION_FAILED`는 기본 30분 동안 사전 계산을 건너뛴다. 제한을 받은 뒤에도 같은 주기로 계속 호출하면 제한이 길어질 수 있고, 키 문제는 설정을 고치기 전까지 재시도가 무의미하다. 성공하면 억제를 즉시 해제한다.
- timeout·원격 서버 오류·응답 형식 오류·잘못된 요청은 다음 주기에 그대로 재시도한다. 일시적일 수 있고 30초 주기는 스스로 충분한 간격이다.
- 두 backoff는 주기보다 짧을 수 없다. 주기보다 짧으면 한 번도 건너뛰지 못해 설정한 의미가 없다.
- backoff 판단을 위해 Provider와 무관한 `RoutingFailureType`(`RATE_LIMITED`, `AUTHENTICATION_FAILED`, `TEMPORARY`)을 도입하고 `RoutingUnavailableException`에 실어 보낸다. 카카오 오류 분류를 이 세 값으로 옮기는 변환은 현재 `DrivingRecommendationService`에 둔다. 다중 Routing Provider를 도입하면 각 adapter로 내린다(ADR-017).
- 공개 API 계약은 바뀌지 않는다. 세 실패 유형 모두 503 `ROUTING_UNAVAILABLE`이며 Provider 상세 오류는 노출하지 않는다. 억제 중에는 직전 스냅샷이 `stale`로 반환된다.
- `MISSING_API_KEY`는 `AUTHENTICATION_FAILED`로 묶는다. 둘 다 설정을 고쳐야 풀리는 영구 실패다.
- 도입하지 않은 것: 지수 backoff, Circuit Breaker, 호출량 카운터·쿼터 관측, 위치 변화량 기반 조건부 재계산.
- **졸음 감지 트리거로 주기를 전환하는 방식은 검토 후 채택하지 않는다(2026-08-04).** 엣지의 졸음 판정은 단일 trigger로 관리모드에 진입하고 4초 단위 판정 3회 연속 통과(12초)로 회복하는 구조이며, 전조 단계가 없어 trigger 시점이 곧 추천이 필요한 시점이다. 그런데 졸음 감지 직후 즉시 추천을 요구하는 제품 구성이 아니고, 요구한다 해도 30초 주기 스냅샷으로 충분하다고 판단했다. 속도·방향 추정 자체가 GPS 근사치이므로 그보다 높은 신선도에 엔드포인트와 상태 관리를 추가할 이유가 없다. 결과적으로 엣지는 졸음 상태를 이 백엔드에 전달하지 않는다.
- 사용량을 더 줄일 다음 후보는 위치 변화량 기반 조건부 재계산 하나로 남는다. 신호 대기·정체·주차에서 외부 호출이 0에 가까워진다.
