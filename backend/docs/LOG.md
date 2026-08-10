# Backend MVP 작업 로그

## Phase 0. 프로젝트 골격

작업 기준: `MVP_BACKEND_IMPLEMENTATION_GUIDE.md`의 **Phase 0. 프로젝트 골격**

### 작업 단위 1: Maven Spring Boot 프로젝트 생성

- `backend`를 Maven 프로젝트 루트로 구성했다.
- Spring Boot 애플리케이션 진입점을 `com.example.restplace.RestPlaceApplication`으로 생성했다.
- Java 컴파일 기준을 21로 설정했다.
- Spring Boot 4.0.7과 MyBatis Spring Boot Starter 4.0.1을 기준으로 Spring MVC, MyBatis, Validation, Actuator 의존성을 추가했다.
- DB 구성은 Phase 0 범위가 아니므로 MyBatis 의존성은 포함하되 JDBC 자동 설정은 임시 제외했다.

### 작업 단위 2: 공통 예외 응답 형식

- 가이드의 오류 응답 예시와 동일하게 `code`, `message`, `details` 필드를 갖는 `ErrorResponse`를 추가했다.
- Bean Validation 실패를 `400 VALIDATION_ERROR` 형식으로 변환하는 전역 예외 처리기를 추가했다.
- `details`는 오류 코드별 키를 직접 갖는 평면 객체로 정의하고 Validation 오류는 필드명을 키로 사용하도록 고정했다.
- 처리되지 않은 예외를 내부 상세 정보 노출 없이 `500 INTERNAL_SERVER_ERROR` 형식으로 변환하도록 구성했다.

### 작업 단위 3: 상태 확인 및 기본 설정

- 애플리케이션 이름을 `restplace`로 설정했다.
- 웹에 노출하는 Actuator 엔드포인트를 `health`로 제한했다.
- 상세 상태 정보는 외부 응답에 노출하지 않도록 설정했다.

### 작업 단위 4: 실행 기반과 문서

- Maven 3.9.16을 사용하는 Maven Wrapper 3.3.4를 포함했다.
- Git 인덱스에 `mvnw` 실행 모드 `100755`를 기록했다.
- `.gitattributes`에서 `mvnw`는 LF, `mvnw.cmd`는 CRLF로 고정했다.
- `.java-version`으로 프로젝트 JDK 버전을 21로 명시했다.
- 빌드 산출물, IDE 설정, `.env`, 로그 파일을 제외하는 `.gitignore`를 추가했다.
- 테스트, 실행, health 확인 방법과 Phase 0의 DB 설정 상태를 `README.md`에 작성했다.
- `DECISIONS.md`에 `backend/`를 프로젝트 루트로 사용한 이유, Spring Boot 4 선택, 임시 DB 자동 설정 제외, 오류 응답 계약, 패키지 순차 생성 원칙을 기록했다.

### 작업 단위 5: 검증

- Spring Context가 정상 생성되고 Actuator 상태가 `UP`인지 확인하는 테스트를 추가했다.
- MockMvc를 통해 Bean Validation, `@RestControllerAdvice`, JSON 직렬화가 함께 동작하고 `400 VALIDATION_ERROR`를 반환하는지 검증했다.
- 공통 500 오류 응답 형식과 내부 예외 메시지 비노출을 확인했다.
- Windows JDK 21.0.12에서 `.\mvnw.cmd test`: 테스트 3건 실행, 실패 0건, 오류 0건, `BUILD SUCCESS`
- POSIX 셸과 JDK 21.0.12에서 `./mvnw test`: 테스트 3건 실행, 실패 0건, 오류 0건, `BUILD SUCCESS`
- Linux Temurin JDK 21.0.11 컨테이너에서 `./mvnw test`: 테스트 3건 실행, 실패 0건, 오류 0건, `BUILD SUCCESS`
- Linux Temurin JDK 21.0.11 컨테이너에서 `./mvnw -DskipTests package`: 실행 가능한 JAR 패키징 성공
- Linux Temurin JDK 21.0.11로 패키징한 JAR 실행: 애플리케이션 시작 성공
- `GET http://localhost:8080/actuator/health`: `{"groups":["liveness","readiness"],"status":"UP"}` 확인
- 검증 후 실행한 애플리케이션 프로세스를 종료했다.

### 작업 단위 6: 리뷰 후 재현성 보완

- Windows의 `core.filemode=false`, `core.autocrlf=true` 환경에서도 이후 커밋에 실행 모드와 LF가 보존되도록 Git 인덱스와 `.gitattributes`를 보완했다.
- 초기 검증이 JDK 25에서 수행된 공백을 해소하기 위해 별도 JDK 21 런타임으로 전체 테스트, 패키징, 실행, health를 다시 검증했다.
- MyBatis의 DB 자동 설정 제외 지점을 `TODO(Phase 1)`로 명시해 후속 제거 작업을 추적하도록 했다.
- README의 health 응답 예시를 실제 응답과 일치시켰다.
- 검증용 애플리케이션 로그 파일을 삭제했다.

## Phase 0 종료 당시 가이드 대비 진행 상태

- 완료: Phase 0의 프로젝트 골격 작업 항목
- 미진행: Phase 1 이후의 Docker, PostGIS, Flyway, GPS API, 도메인 로직, 외부 Routing API, 배포 구성
- 가이드 원문은 변경하지 않았다.

## Phase 1. Docker 개발 환경

작업 기준: `MVP_BACKEND_IMPLEMENTATION_GUIDE.md`의 **Phase 1. Docker 개발 환경**

### 작업 단위 1: 개발 및 운영 이미지

- JDK 21, Maven Wrapper, 소스 bind mount, Maven cache volume을 사용하는 `Dockerfile.dev`를 추가했다.
- Actuator healthcheck에 사용할 `curl`을 개발 이미지에 포함했다.
- JDK 21 builder와 JRE 21 runtime으로 구성된 멀티 스테이지 운영용 `Dockerfile`을 추가했다.
- Git, IDE 설정, 빌드 결과, `.env`, 로그, 문서가 이미지 컨텍스트에 포함되지 않도록 `.dockerignore`를 추가했다.

### 작업 단위 2: Docker Compose 개발 환경

- `app-dev`, `postgis-dev` 두 서비스로 `compose.dev.yml`을 구성했다.
- PostGIS는 `postgis/postgis:17-3.5` 이미지를 사용한다.
- 앱은 PostGIS healthcheck가 통과한 뒤 시작하도록 `depends_on.condition=service_healthy`를 설정했다.
- 앱 healthcheck는 `/actuator/health`, DB healthcheck는 `pg_isready`를 사용한다.
- Maven cache와 PostgreSQL 데이터에 각각 named volume을 사용한다.
- DB의 `5432` 포트는 Compose 네트워크에만 expose하고 호스트에는 publish하지 않는다.

### 작업 단위 3: 환경변수와 비밀값

- DB 호스트, 포트, DB명, 사용자명, 비밀번호를 Spring 설정의 환경변수로 분리했다.
- Compose의 `DB_PASSWORD`는 값이 없으면 실행을 중단하는 필수 변수로 선언했다.
- `.env`와 `.env.*`는 Git에서 제외하고, 비밀번호 값이 비어 있는 `.env.example`만 추가했다.
- API Key와 실제 DB 비밀번호는 저장소 파일에 추가하지 않았다.

### 작업 단위 4: PostgreSQL 연결과 Flyway

- PostgreSQL JDBC Driver, Spring Boot Flyway starter, Flyway PostgreSQL 모듈을 추가했다.
- Phase 0의 `DataSourceAutoConfiguration` 제외를 제거했다.
- `V1__enable_postgis.sql` 초기 마이그레이션을 추가했다.
- `local` 프로필에서는 health component를 노출해 DB 연결 상태를 확인할 수 있도록 했다.
- DB가 없는 단위 테스트에서는 테스트 속성으로 DataSource 자동 설정만 제외했다.

### 작업 단위 5: 검증 결과

- `.\mvnw.cmd test`: 테스트 3건, 실패 0건, 오류 0건, `BUILD SUCCESS`
- 비밀번호 미설정 상태의 `docker compose -f compose.dev.yml config`: 의도대로 실패
- 검증용 비밀번호를 프로세스 환경변수로 주입한 `docker compose -f compose.dev.yml config --quiet`: 성공
- `docker compose -f compose.dev.yml up --build --wait`: 이미지 빌드 및 두 서비스 기동 성공
- `app-dev`: healthy
- `postgis-dev`: healthy
- `/actuator/health`: 전체 `UP`, `db` component `UP`
- HikariCP가 `jdbc:postgresql://postgis-dev:5432/restplace` 연결을 생성한 로그 확인
- Flyway V1 마이그레이션 성공 및 `flyway_schema_history`의 `1|true` 확인
- `PostGIS_Version()`: PostGIS 3.5 확인
- `restplace-dev_maven-cache`, `restplace-dev_postgis-data` named volume 생성 확인
- PostGIS 컨테이너에 호스트 포트 binding이 없음을 확인
- `docker build -t restplace-phase1-prod:test -f Dockerfile .`: 운영 이미지 빌드 성공
- 운영 이미지 실행 후 `/actuator/health`와 `db` component `UP` 확인
- 검증 완료 후 임시 컨테이너, 네트워크, 검증용 데이터 및 cache volume을 제거했다.

## 가이드 대비 최신 진행 상태

- 완료: Phase 0 프로젝트 골격
- 완료: Phase 1 Docker 개발 환경, 운영 이미지, PostGIS, 환경변수, healthcheck, named volume, Flyway 초기 마이그레이션
- 미진행: Phase 2 GPS 좌표 수신 및 이후 모든 Phase
- 가이드 원문은 변경하지 않았다.

### Phase 1 리뷰 후 보완

- README의 DB 없는 단독 Maven 실행 안내와 Phase 0 임시 DB 설명을 제거하고, Phase 1의 실제 DB 필수 조건으로 수정했다.
- 로컬 Maven 실행용 `compose.local-db.yml`을 추가해 PostGIS를 loopback 주소에만 선택적으로 publish하도록 했다.
- `.env.example`을 가이드 14.1의 프로필, DB, Routing 환경변수 계약과 개발 포트 설정까지 확장했다. 비밀값은 비워 두었다.
- `compose.debug.yml`을 추가해 override 사용 시에만 JDWP와 디버그 포트를 활성화하도록 했다.
- `/workspace/target`을 `build-output` named volume으로 분리해 호스트와 컨테이너의 빌드 결과 충돌을 방지했다.
- DevTools와 `docker compose exec app-dev ./mvnw compile` 개발 절차를 추가했다.
- 자동 DB 통합 테스트는 Phase 4 Testcontainers 범위임을 남은 검증 공백으로 기록했다.
- PostGIS 확장 생성 권한, 운영 이미지 non-root/HEALTHCHECK, 운영 프로필 health 노출 정책을 후속 Phase 위험으로 기록했다.

### Phase 1 리뷰 후 보완 검증

- `.\mvnw.cmd test`: 테스트 3건, 실패 0건, 오류 0건, `BUILD SUCCESS`
- 기본 `docker compose -f compose.dev.yml up --build --wait`: `app-dev`, `postgis-dev` 모두 healthy
- `/actuator/health`: 전체 `UP`, `db` component `UP`
- 호스트의 기존 `target` JAR 수정 시각이 Compose 빌드 전후 동일함을 확인하여 `build-output` named volume 격리를 검증했다.
- 컨테이너에서 `./mvnw compile`: `BUILD SUCCESS`; DevTools의 `restartedMain` 재기동, HikariCP 재연결, Flyway 검증, health `UP`을 확인했다.
- `/workspace/target`은 named volume 마운트 지점이므로 Maven `clean`이 마운트 루트 삭제 단계에서 실패한다. 개발 재컴파일 명령은 `compile`로 고정하고 README에 제약을 기록했다.
- `compose.debug.yml` override 기동: JDWP `5005` 포트 publish 및 `Listening for transport dt_socket at address: 5005` 로그 확인, 애플리케이션 health `UP`
- `compose.local-db.yml` 병합 설정: PostGIS를 `127.0.0.1:${DB_HOST_PORT:-5432}`에만 선택적으로 publish하도록 확인했다.
- 최종 검증 후 Compose 컨테이너, 네트워크, named volume과 검증용 `restplace-phase1-prod:test`, `restplace-dev-app-dev:latest` 이미지를 제거했다.

## Phase 2. GPS 좌표 수신

작업 기준: `MVP_BACKEND_IMPLEMENTATION_GUIDE.md`의 **Phase 2. GPS 좌표 수신**과 현재 API 계약

### 작업 단위 1: GPS API 계층

- `POST /api/v1/driving/location` Controller를 추가하고 HTTP 요청·응답만 담당하도록 했다.
- 필수값과 좌표 범위를 검증하는 `GpsLocationRequest`, 성공 여부와 버퍼 개수를 표현하는 `GpsLocationResponse`를 추가했다.
- `GpsLocationService`가 요청 DTO를 도메인 모델로 변환하고 버퍼에 저장하도록 했다.
- `GpsLocation` 도메인 모델에 위도, 경도, UTC 측정 시각, 선택 정확도 반경을 저장한다.

### 작업 단위 2: 최근 위치 메모리 버퍼

- `GpsLocationBuffer` 인터페이스와 `InMemoryGpsLocationBuffer` 구현을 추가했다.
- 최근 위치를 FIFO 입력 순서로 보관하고 최대 크기를 넘으면 가장 오래된 위치를 제거한다.
- `ReentrantLock`으로 추가·조회 연산을 보호하고 외부에는 불변 스냅샷을 반환한다.
- `app.gps.buffer-size`와 `app.gps.max-age`의 기본값을 각각 15개, 15초로 설정하고 `APP_GPS_BUFFER_SIZE`, `APP_GPS_MAX_AGE` 환경변수를 Compose와 `.env.example`에 연결했다.
- 현재 계약에는 장치·세션 식별자가 없으므로 단일 주행 세션용으로 구현했다. 장치별·세션별 분리와 세션 객체 만료 정책은 후속 과제로 남겼다.

### 작업 단위 3: 입력 검증과 오류 응답

- 위도는 `-90.0` 이상 `90.0` 이하, 경도는 `-180.0` 이상 `180.0` 이하로 검증한다.
- 위도, 경도, 측정 시각은 필수이고 정확도 반경은 값이 있을 때 `0` 이상으로 검증한다.
- 요청 DTO에 nullable 객체 타입을 사용해 필수값 누락과 숫자 0을 구분한다.
- 잘못된 JSON, 필드 타입, 날짜 형식은 공통 `400 MALFORMED_REQUEST`로 처리한다.
- 지원하지 않는 HTTP 메서드는 공통 `405 METHOD_NOT_ALLOWED`로 처리한다.

### 작업 단위 4: 시간 처리

- 요청에서는 UTC offset을 포함하는 `OffsetDateTime`을 사용한다.
- 서비스에서 서버 기본 타임존을 사용하지 않고 UTC `Instant`로 정규화해 도메인 모델에 저장한다.
- GPS 측정 시각을 서버 현재 시각으로 덮어쓰지 않는다.

### 작업 단위 5: 자동 테스트

- Controller 테스트 21건을 실제 Spring MVC slice인 `@WebMvcTest`로 실행해 정상 요청, 선택 정확도 생략, 필수값 누락, 위도·경도 경계와 범위 초과, 음수 정확도, 잘못된 날짜·타입·JSON, 측정 시각 도메인 오류 매핑, 404, 405, 415를 검증했다.
- Buffer 테스트 6건으로 단일·다중 저장, FIFO 축출, 시간 만료, 불변 스냅샷, 동시 쓰기 안전성을 검증했다.
- Service 테스트 3건으로 DTO의 도메인 변환, UTC 정규화, 미래 시각 거부, 오래된 시각 거부를 검증했다.
- 기존 테스트를 포함한 `.\mvnw.cmd test`: 총 33건, 실패 0건, 오류 0건, `BUILD SUCCESS`

### 작업 단위 6: Docker 실제 호출 검증

- 프로세스 환경변수로만 검증용 DB 비밀번호를 주입하고 `docker compose -f compose.dev.yml up --build --wait`를 실행했다.
- `app-dev`, `postgis-dev`가 모두 healthy 상태로 기동했다.
- `GET /actuator/health`: 전체 `UP`, `db` component `UP`
- 정상 GPS 요청: HTTP 200, `success=true`, `accepted=true`, `bufferedLocationCount=1`
- 위도 `91.0` 요청: HTTP 400, `VALIDATION_ERROR`, `details.latitude` 확인
- 지원하지 않는 GET 요청: HTTP 405, `METHOD_NOT_ALLOWED` 확인
- 검증 후 이번 작업에서 생성한 Compose 컨테이너, 네트워크, named volume과 개발 이미지를 제거했다.

### 가이드 대비 진행 상태

- 완료: Phase 0 프로젝트 골격
- 완료: Phase 1 Docker 개발 환경
- 완료: Phase 2 GPS 위치 수신 API와 단일 세션 크기 제한 메모리 버퍼
- 후속: 장치·세션 식별 계약, 시간 역전·중복·세션 객체 만료 정책
- 미진행: Phase 3 거리·속도·방향·정차·이상치 계산 및 이후 모든 Phase

### Phase 2 리뷰 후 보완

- 알 수 없는 경로의 `NoResourceFoundException`을 공통 `404 NOT_FOUND`로 처리해 catch-all 500 응답을 방지했다.
- 지원하지 않는 Content-Type을 공통 `415 UNSUPPORTED_MEDIA_TYPE`으로 처리했다.
- 잘못된 JSON 필드 타입과 날짜 형식은 Jackson 경로에서 안전한 필드명만 추출해 `MALFORMED_REQUEST.details`에 제공한다.
- UTC `Clock`을 주입하고 미래 측정 시각과 최대 보관 시간보다 오래된 측정 시각을 `400 INVALID_RECORDED_AT`으로 거부한다.
- 버퍼가 추가·조회 시 15초가 지난 좌표를 제거하도록 max-age 정책을 구현했다.
- 설정 기본값을 Configuration Properties에도 지정해 YAML 키가 없더라도 15개/15초 기본값을 사용한다.
- API 경로, 필드명, 설정 키 및 성공·오류 응답 계약이 가이드 예시와 다른 이유를 ADR-009에 기록했다.

### Phase 2 리뷰 후 보완 검증

- `@WebMvcTest`, Service, Buffer 대상 테스트 30건: 실패 0건, 오류 0건, `BUILD SUCCESS`
- `docker compose -f compose.dev.yml up --build --wait`: `app-dev`, `postgis-dev` 모두 healthy
- `/actuator/health`: HTTP 200, 전체 `UP`, `db` component `UP`
- 현재 시각 GPS 요청: HTTP 200, `bufferedLocationCount=1`
- 미래 30초 GPS 요청: HTTP 400, `INVALID_RECORDED_AT`
- 과거 30초 GPS 요청: HTTP 400, `INVALID_RECORDED_AT`
- `Content-Type: text/plain`: HTTP 415, `UNSUPPORTED_MEDIA_TYPE`
- 존재하지 않는 경로: HTTP 404, `NOT_FOUND`
- 첫 좌표 입력 16초 후 새 좌표 입력: `bufferedLocationCount=1`로 max-age 축출 확인
- Linux Temurin JDK 21.0.11 개발 컨테이너에서 전체 테스트 32건: 실패 0건, 오류 0건, `BUILD SUCCESS` 확인 후 도메인 오류 매핑 회귀 테스트 1건을 추가했다.
- 검증 후 이번 실행에서 생성한 Compose 컨테이너, 네트워크, named volume과 개발 이미지를 제거했다.

## Phase 3. 최근 GPS 좌표 기반 주행 상태 계산

작업 기준: `MVP_BACKEND_IMPLEMENTATION_GUIDE.md`의 **Phase 3. 최근 GPS 좌표 기반 주행 상태 계산**과 현재 API 계약

### 작업 단위 1: 거리·속도·방향 계산기

- Haversine 거리 계산기를 추가하고 지구 반지름 `6,371,000m`, 라디안 변환, 부동소수점 입력 제한을 적용했다.
- initial bearing 계산기를 추가하고 결과를 `0` 이상 `360` 미만으로 정규화했다.
- 인접 좌표 구간의 시간 차이, 거리, m/s, km/h를 계산하는 구간 계산기를 추가했다.
- 시간 차이가 0 이하이거나 최대 구간 시간을 초과한 구간, 최대 속도를 초과한 구간은 계산 대상에서 제외했다.

### 작업 단위 2: GPS 품질과 정차 정책

- 정확도 반경이 없으면 좌표를 사용하고, 설정된 최대 정확도 반경을 초과하면 계산에서 제외하는 품질 정책을 추가했다.
- 대표 속도와 전체 이동 거리가 모두 임계값 미만이고 유효 관측 조건을 만족할 때만 정차로 판정하는 정책을 추가했다.
- 계산 임계값을 `app.gps.*` 설정과 `APP_GPS_*` 환경변수로 외부화하고 Java 기본값과 설정값 검증을 추가했다.

### 작업 단위 3: 주행 상태 서비스

- 버퍼의 불변 스냅샷을 요청당 한 번만 읽어 품질 필터링, 인접 구간 계산, 이상치 제외, 대표값 계산을 수행한다.
- 대표 속도는 전체 유효 거리 합을 전체 유효 시간 합으로 나누고, 대표 방향은 최소 이동 거리 이상인 가장 최근 유효 구간으로 계산한다.
- 단일 GPS 스파이크는 최대 속도 정책으로 제외해 대표 속도를 왜곡하지 않도록 했다.
- 계산 가능 여부, m/s와 km/h 속도, bearing, 정차 여부, 사용·제외 좌표/구간 수, 최신 측정 시각을 도메인 상태로 표현했다.
- 계산 불가 시 임의의 0을 반환하지 않고 nullable 계산값과 명시적인 사유를 반환한다.

### 작업 단위 4: 주행 상태 조회 API

- `GET /api/v1/driving/state`를 추가해 현재 단일 세션 버퍼의 계산 상태를 반환한다.
- 성공 envelope는 기존 Phase 2 계약인 `{success,data,error}`를 유지했다.
- 좌표 없음, 좌표 부족, 모든 좌표의 낮은 정확도, 유효 구간 없음은 HTTP 200의 `calculable=false`와 사유로 구분한다.
- POST 이외의 저장 API 계약, DB 저장, 장소 검색, 경로 탐색, 추천 기능은 변경하거나 구현하지 않았다.

### 작업 단위 5: 자동 테스트

- 거리 계산 5건으로 동일 좌표, 서울-부산, 초근거리, 날짜변경선, 적도·본초자오선 경계를 검증했다.
- 방향 계산 3건으로 동서남북 방향, 범위 정규화, 360도 인접값을 검증했다.
- 구간 계산 4건으로 소수 초 시간, m/s·km/h 변환, 0·역전 시간, 최대 시간, 최대 속도를 검증했다.
- 품질 정책 3건과 정차 정책 4건으로 임계값 경계를 검증했다.
- 주행 상태 서비스 14건으로 좌표 0·1개, 대표 속도 가중 계산, 낮은 정확도, 시간 역전, 비현실 속도, 단일 스파이크, 방향, 정지 노이즈, 스냅샷 단일 조회를 검증했다.
- 실제 Spring MVC slice 4건으로 계산 가능·불가 JSON 계약, 지원하지 않는 메서드 405, 알 수 없는 경로 404를 검증했다.
- 설정 바인딩 3건으로 Java 기본값, 환경 재정의, 0·음수 임계값의 기동 실패를 검증했다.
- 기존 테스트를 포함한 호스트 `.\mvnw.cmd test`: 총 73건, 실패 0건, 오류 0건, `BUILD SUCCESS`

### 가이드 대비 진행 상태

- 완료: Phase 0 프로젝트 골격
- 완료: Phase 1 Docker 개발 환경
- 완료: Phase 2 GPS 위치 수신 API와 최근 좌표 버퍼
- 완료: Phase 3 거리·속도·방향·정차·이상치 계산과 주행 상태 조회 API
- 의도적 차이: 대표 속도는 구간 속도 중앙값 대신 측정 간격을 반영하는 `전체 유효 거리 / 전체 유효 시간`을 사용한다.
- 의도적 차이: 보정 근거가 없는 confidence 수치 대신 사용·제외 개수와 계산 불가 사유를 제공한다.
- 미진행: Phase 4 장소 데이터 구축 및 이후 모든 Phase

### 작업 단위 6: Java 21 및 Docker 실제 호출 검증

- Linux Temurin JDK 21.0.11 개발 컨테이너에서 전체 테스트 73건을 실행해 실패 0건, 오류 0건, `BUILD SUCCESS`를 확인했다.
- 프로세스 환경변수로만 검증용 DB 비밀번호를 주입하고 `docker compose -f compose.dev.yml up --build --wait`를 실행했다.
- `app-dev`, `postgis-dev`가 모두 healthy로 기동했고 `/actuator/health`의 전체 상태와 `db` component가 `UP`임을 확인했다.
- 좌표가 없는 상태는 `calculable=false`, `NO_RECENT_POINTS`로 응답했다.
- 동쪽 이동 좌표 3개는 `4.4108m/s`, `15.8790km/h`, bearing 약 `90°`, `stationary=false`, 좌표 3개·구간 2개 사용으로 계산됐다.
- 미세 이동 좌표 3개는 `0.0441m/s`, bearing `null`, `stationary=true`로 계산됐다.
- 정확도 `100m` 좌표 2개는 모두 제외되어 `ALL_POINTS_LOW_ACCURACY`, `ignoredPointCount=2`가 됐다.
- 1초 동안 약 1.4km 이동한 구간은 최대 속도를 초과해 `NO_VALID_SEGMENTS`, `ignoredSegmentCount=1`이 됐다.
- 동일 측정 시각의 좌표 2개는 시간 차이 0 구간으로 제외되어 `NO_VALID_SEGMENTS`, `ignoredSegmentCount=1`이 됐다.
- 존재하지 않는 경로 404 `NOT_FOUND`, `text/plain` 요청 415 `UNSUPPORTED_MEDIA_TYPE`, 위도 91 요청 400 `VALIDATION_ERROR`, GPS 입력 경로의 GET 405 `METHOD_NOT_ALLOWED`를 확인했다.
- 검증 전 관련 Docker 자원이 없음을 확인했으며, 검증 후 이번 실행에서 생성한 Compose 컨테이너, 네트워크, 세 named volume과 `restplace-dev-app-dev:latest` 이미지만 제거했다.

## Phase 3 리뷰 후 가이드 정렬 보완

작업 기준: Claude Code 검증 결과와 `MVP_BACKEND_IMPLEMENTATION_GUIDE.md`의 Phase 3 정책

### 보완 작업 단위 1: COLLECTING과 READY

- 기존 2개 좌표 계산 정책을 가이드의 최소 유효 좌표 5개, 최소 관찰 시간 4초 정책으로 변경했다.
- 두 조건을 모두 만족하기 전에는 `COLLECTING`, `calculable=false`이며 속도, bearing, stationary, confidence는 명시적인 `null`이다.
- 조건 충족 후 유효 구간이 있으면 `READY`, `calculable=true`로 반환한다.
- 응답에 관측·유효·요구 좌표 수와 실제·요구 관찰 시간을 추가했다.

### 보완 작업 단위 2: 중앙값 속도와 20m bearing

- 대표 속도를 거리 합÷시간 합에서 유효 구간 속도의 중앙값으로 변경하고 홀수·짝수 중앙값 계산을 별도 순수 계산기로 분리했다.
- 최대 속도 기본값을 시속 200km에 해당하는 `55.5556m/s`로 변경했다.
- 최신 유효 좌표를 기준으로 과거 방향을 탐색해 20m 이상 떨어진 가장 가까운 과거 유효 좌표에서 최신 좌표로 bearing을 계산한다.
- 전체 이동이 20m 미만이거나 정차 상태이면 bearing은 `null`이다.

### 보완 작업 단위 3: 관찰 시간과 정차

- 정차 판정에 최소 유효 좌표 5개와 최소 관찰 시간 4초를 실제 임계값으로 적용했다.
- 0.2초 간격의 짧은 표본만으로 정차를 확정하지 않고 `COLLECTING`으로 유지한다.
- 수집 조건을 만족한 뒤 중앙값 속도 `1m/s` 미만과 누적 이동 거리 `5m` 미만을 함께 만족할 때만 정차로 확정한다.

### 보완 작업 단위 4: 원본 인접 구간과 회계

- 품질 필터 후 좌표 목록을 재연결하지 않고 원본 스냅샷의 인접 좌표 쌍만 후보 구간으로 검사한다.
- `A(정상)-B(저정확도)-C(정상)`에서 A-B와 B-C를 제외하며 A-C 구간을 만들지 않는다.
- `observedPointCount`, `validPointCount`, `usedPointCount`, `ignoredPointCount`, `candidateSegmentCount`, `usedSegmentCount`, `ignoredSegmentCount`를 응답에 추가했다.
- `usedPointCount + ignoredPointCount = observedPointCount`, `usedSegmentCount + ignoredSegmentCount = candidateSegmentCount`를 서비스 테스트로 고정했다.

### 보완 작업 단위 5: confidence

- confidence 계산을 별도 정책 클래스로 분리하고 결과를 `0..1`로 제한했다.
- 가중치는 유효 좌표 충족도 35%, 유효 구간 비율 30%, 최신 좌표 신선도 20%, 상태 일관성 15%다.
- 이동 일관성은 유효 구간 bearing의 원형 resultant length를 사용하고 정차 일관성은 정차 거리 임계값 대비 누적 거리로 계산한다.
- 근거가 부족한 `COLLECTING` 상태에서는 confidence를 `null`로 반환한다.

### 보완 작업 단위 6: 설정과 JSON 계약

- `GpsProperties` 기본값을 `static final` 상수로 중앙화하고 중복 값을 가진 편의 생성자를 제거했다.
- `min-valid-points`, `min-observation-duration`, `min-bearing-displacement-meters`와 대응 환경변수를 추가했다.
- Controller 테스트에서 JSON 경로 존재와 명시적인 null을 `hasJsonPath()`와 `nullValue()`로 각각 검증한다.
- 성공·오류 envelope와 기존 Phase 2 수신 API 계약은 변경하지 않았으며 DTO 중복은 Phase 7 전 기술 부채로 유지한다.

### 보완 자동 테스트 결과

- 중앙값 계산 3건과 confidence 정책 4건을 새로 추가했다.
- 주행 상태 서비스 17건으로 0·1·2·4개 COLLECTING, 5개/4초 미만 COLLECTING, READY, 중앙값, GPS 튐, 20m bearing, 정차, 회계, 비인접 연결 금지, confidence 저하를 검증했다.
- 실제 Spring MVC 상태 Controller 테스트 5건으로 READY·COLLECTING·bearing null·confidence null·unavailableReason null과 404·405를 검증했다.
- 기존 Phase 2 Controller 21건을 포함한 호스트 전체 테스트: 총 84건, 실패 0건, 오류 0건, `BUILD SUCCESS`
- Linux Temurin JDK 21.0.11 전체 테스트: 총 84건, 실패 0건, 오류 0건, `BUILD SUCCESS`

### 보완 Docker 실제 호출 검증

- `docker compose -f compose.dev.yml up --build --wait`: `app-dev`, `postgis-dev` 모두 healthy
- `/actuator/health`: 전체 `UP`, `db` component `UP`
- 이동 좌표 2개: `COLLECTING`, confidence와 계산값 `null`
- 이동 좌표 4개: `COLLECTING`, confidence와 계산값 `null`
- 4초 동안 이동 좌표 5개: `READY`, `10.0038m/s`, bearing 약 `90°`, confidence `0.9945`
- 구간 속도 약 `[4,5,6,7]m/s`: 중앙값 `5.5012m/s`, bearing 약 `90°`
- 총 이동 20m 미만: `READY`, bearing `null`
- 4초 동안 동일 위치 5개: `READY`, `stationary=true`, bearing `null`
- 저정확도 중간 좌표를 포함한 6개: 후보 구간 5개, 사용 3개, 제외 2개로 비인접 구간이 생성되지 않음을 확인했다.
- 위 저정확도 시나리오에서 좌표 사용 4개+제외 2개=관측 6개, 구간 사용 3개+제외 2개=후보 5개를 확인했다.
- 404 `NOT_FOUND`, 415 `UNSUPPORTED_MEDIA_TYPE`, 405 `METHOD_NOT_ALLOWED` 공통 오류 응답을 확인했다.
- 검증 전 관련 Docker 자원이 없음을 확인했으며, 검증 후 이번 실행에서 생성한 Compose 컨테이너, 네트워크, 세 named volume과 개발 이미지만 제거했다.

## Phase 3 두 번째 리뷰 후 최종 최소 보완

### 최종 보완 작업 단위 1: bearing과 confidence 정합성

- READY 이동 상태라도 대표 bearing이 `null`이면 이동 일관성 점수를 0으로 처리한다.
- 방향 일관성 계산에는 대표 bearing 기준과 동일하게 20m 이상 이동한 유효 구간만 포함한다.
- Phase 5에서는 bearing이 `null`인 상태에 방향 가중치를 적용하지 않아야 한다는 결정을 ADR-011에 기록했다.

### 최종 보완 작업 단위 2: 최신 유효 좌표 freshness

- confidence freshness 기준을 전체 관측 최신점에서 정확도 기준을 통과한 최신 유효 좌표로 변경했다.
- 응답의 `latestRecordedAt`은 관측 현황을 위해 전체 스냅샷 최신 시각을 유지하며 confidence 내부 기준과 의미를 구분했다.
- 정상 좌표 5개 뒤 최신 저정확도 좌표를 추가하는 서비스 테스트에서 최신 유효 좌표의 기존 freshness가 유지됨을 수치로 검증했다.

### 최종 보완 작업 단위 3: 테스트 설정 fixture와 중앙값 방어

- `GpsPropertiesTestFixture`를 추가해 프로덕션 `GpsProperties.DEFAULT_*` 상수에서 테스트 기본 설정을 생성한다.
- builder로 버퍼 크기, 보관 시간, 최대 속도, 최대 구간 시간 등 특정 테스트에 필요한 값만 재정의한다.
- Java 기본값과 `application.yml` 기본값은 각각 YAML 없는 안전 바인딩과 실행 환경 계약을 위해 의도적으로 함께 유지한다.
- 중앙값 계산기는 빈 목록에서 일반 예외를 던지지 않고 `OptionalDouble.empty()`를 반환하며 서비스도 이를 계산 불가 상태로 방어한다.

### 최종 보완 작업 단위 4: 문서 결정 정리

- ADR-010 상태를 `ADR-011로 대체됨`으로 변경하고 현재 유효 정책이 ADR-011임을 명시했다.
- READY에서 point coverage가 항상 1로 포화되어 최소 수집 조건 게이트 역할만 한다는 한계와 후속 대안을 기록했다.
- 중앙값이 GPS 튐에 강하지만 구간 시간을 가중하지 않고 짧은 구간 잡음의 영향을 받을 수 있다는 트레이드오프를 기록했다.

### 최종 보완 테스트 및 실제 호출 검증

- 호스트 전체 테스트: 총 88건, 실패 0건, 오류 0건, `BUILD SUCCESS`
- Linux Temurin JDK 21.0.11 전체 테스트: 총 88건, 실패 0건, 오류 0건, `BUILD SUCCESS`
- `docker compose -f compose.dev.yml up --build --wait`: `app-dev`, `postgis-dev` 모두 healthy
- `/actuator/health`: 전체 `UP`, `db` component `UP`
- 20m 미만 이동: READY, bearing `null`, confidence 약 `0.845`
- 20m 이상 일정 방향 이동: READY, bearing 약 `90°`, confidence 약 `0.991`
- 최신 저정확도 좌표 추가 전후: 응답 최신 시각은 갱신되지만 confidence는 최신 유효 좌표 freshness를 유지하며 약 `0.965`에서 `0.904`로 감소
- 좌표 없음 COLLECTING: confidence `null`
- 404 `NOT_FOUND`, 415 `UNSUPPORTED_MEDIA_TYPE`, 405 `METHOD_NOT_ALLOWED`, 400 `VALIDATION_ERROR` 유지
- 검증 전 관련 Docker 자원이 없음을 확인했으며, 검증 후 이번 실행에서 생성한 Compose 컨테이너, 네트워크, 세 named volume과 개발 이미지만 제거했다.

## Phase 3 방향 confidence 최종 보완

작업 기준: Claude Code 최종 검증 결과의 방향 confidence 결함과 관련 회귀 테스트

### 최종 보완 작업 단위 1: 연속 유효 체인과 방향 관측 창

- 속도 계산에서 검증한 원본 인접 구간 결과를 그대로 사용해 연속 유효 체인을 구성한다.
- 두 끝점의 정확도, 양수 시간 순서, 최대 구간 시간, 최대 속도를 모두 통과한 인접 구간만 체인에 포함한다.
- 제외 구간을 만나면 체인을 끊어 저정확도 좌표나 잘못된 시각·비현실 속도 구간을 가로지르는 방향 창을 만들지 않는다.
- 각 체인의 끝점마다 과거로 탐색해 Haversine 직선거리 20m 이상을 처음 만족하는 가장 가까운 시작점과의 initial bearing을 방향 표본으로 만든다.
- 대표 bearing도 최신 유효 체인의 최신 좌표에서 같은 20m 관측 창 규칙으로 계산한다.

### 최종 보완 작업 단위 2: 방향 일관성과 confidence

- 이동 방향 일관성은 위 20m 관측 창 표본들의 원형 resultant length로 계산한다.
- 대표 bearing이 `null`이거나 방향 표본이 없으면 이동 방향 일관성은 0으로 유지한다.
- confidence 공식과 35%·30%·20%·15% 가중치는 변경하지 않았다.
- 10m 간격처럼 개별 인접 구간이 20m 미만이어도 누적 관측 창으로 방향 근거를 만들며, 2m 간격 총 8m 이동은 방향 근거를 만들지 않는다.

### 최종 보완 작업 단위 3: 테스트 fixture

- `GpsPropertiesTestFixture.Builder`가 GPS 설정 10개 전체를 선택적으로 재정의하도록 완성했다.
- 기본값은 모두 `GpsProperties.DEFAULT_*`에서 읽고 각 테스트는 필요한 임계값만 변경한다.
- duration 기본값 파싱은 Spring Boot의 `DurationStyle.detectAndParse`를 사용한다.
- `15s`, `1500ms`, `2m`, `PT15S` 파싱 회귀 테스트를 추가했다.

### 최종 보완 작업 단위 4: 정책 문서

- ADR-011의 대표 bearing과 confidence 상단 정의를 연속 유효 체인의 20m 관측 창 정책으로 수정했다.
- 개별 인접 구간 20m 조건이 아니며 제외 인접 구간을 가로질러 방향 표본을 만들지 않는다고 명시했다.
- ADR-010을 포함한 과거 결정 기록은 삭제하지 않았다.

### 최종 보완 자동 테스트 결과

- 방향 관측 계산기 테스트 5건으로 10m 누적 창, 총 8m 미세 이동, 25m 구간, 곡선 경로, 제외 구간 단절을 검증했다.
- 주행 상태 서비스 테스트를 21건으로 확대해 10m·2m·25m confidence 관계, 곡선 경로 confidence 저하, 저정확도·잘못된 시각·비현실 속도 구간 횡단 금지를 검증했다.
- 테스트 fixture 테스트 3건으로 프로덕션 기본값, 10개 속성 재정의, Spring Boot duration 형식을 검증했다.
- 호스트 `.\mvnw.cmd test`: 총 97건, 실패 0건, 오류 0건, `BUILD SUCCESS`
- Linux Temurin JDK 21.0.11 `./mvnw test`: 총 97건, 실패 0건, 오류 0건, `BUILD SUCCESS`

### 최종 보완 Docker 실제 호출 검증

- `docker compose -f compose.dev.yml up --build --wait`: `app-dev`, `postgis-dev` 모두 healthy
- `/actuator/health`: HTTP 200, 전체 `UP`, `db` component `UP`
- 좌표 없음: `COLLECTING`, confidence `null`, `NO_RECENT_POINTS`
- A, 10m 간격 좌표 5개: `READY`, bearing `90.0°`, confidence `0.9824682140`
- B, 2m 간격 좌표 5개: `READY`, bearing `null`, confidence `0.8331227976`
- C, 25m 간격 좌표 5개: `READY`, bearing `90.0°`, confidence `0.9828992457`
- A와 B의 confidence 차이는 약 `0.14935`로 방향 일관성 가중치가 유의미하게 반영됐다.
- 세 confidence는 모두 `0..1` 범위이며 10m와 25m 직선 이동 모두 방향 근거가 있는 정상 이동으로 처리됐다.
- 404 `NOT_FOUND`, 405 `METHOD_NOT_ALLOWED`, 415 `UNSUPPORTED_MEDIA_TYPE`, 400 `MALFORMED_REQUEST` 공통 오류 계약을 확인했다.
- 검증 전 관련 Docker 자원이 없음을 확인했으며, 검증 후 이번 실행에서 생성한 Compose 컨테이너, 네트워크, 세 named volume과 개발 이미지만 제거했다.

### 가이드 대비 진행 상태

- 완료: Phase 0 프로젝트 골격
- 완료: Phase 1 Docker 개발 환경
- 완료: Phase 2 GPS 위치 수신 API와 최근 좌표 버퍼
- 완료: Phase 3의 거리·속도·방향·정차·confidence 계산 및 방향 관측 창 최종 보완
- 미진행: Phase 4 장소 데이터 구축 및 이후 모든 Phase

## Phase 4 장소 데이터 모델 및 PostGIS 반경 검색

작업 기준: `MVP_BACKEND_IMPLEMENTATION_GUIDE.md`의 Phase 4 범위만 구현했다. 기존 Phase 0~3 코드는 장소 검색 서비스 의존성을 격리하기 위한 테스트 설정 외에는 변경하지 않았고, 공개 HTTP API와 Phase 5의 방향 필터·점수·Routing·ETA·추천 기능은 추가하지 않았다.

### 작업 단위 1: Flyway 장소 스키마와 기준 데이터

- `V2__create_place_tables.sql`을 추가해 `place_types`, `places` 테이블과 제약조건을 생성했다.
- 장소 좌표는 meter 단위 거리 검색을 위해 `geography(Point, 4326)`로 저장한다.
- `places.category`는 `place_types.code`를 참조하며, 장소명 필수·방향 힌트 허용값·`(source, external_place_id)` 유일성을 DB 제약으로 보장한다.
- 활성 장소 검색에 맞춰 `geom` GiST partial index, category partial index, 노선·방향 partial index를 추가했다.
- `V3__seed_place_types.sql`로 `REST_AREA`, `DROWSINESS_SHELTER`, `PARKING`, `CAFE`, `CONVENIENCE_STORE` 기준 유형 5개를 삽입했다.
- 기존 적용 migration인 `V1__enable_postgis.sql`은 수정하지 않았다.

### 작업 단위 2: 장소 도메인과 검색 계약

- `PlaceCategory`, `Place`로 장소 유형과 장소 도메인 정보를 표현했다.
- `NearbyPlaceSearchCondition`은 위도·경도·반경·limit을 생성 시 검증하고 null/빈 category 목록을 전체 유형 검색으로 정규화한다.
- 반경은 `0 < radiusMeters <= 100000`, limit은 `1..100`으로 제한한다.
- `NearbyPlace`는 장소 기본 정보, 원본 위도·경도와 실수형 meter 거리 값을 반환한다.

### 작업 단위 3: MyBatis PostGIS 검색

- `PlaceMapper`와 `PlaceMapper.xml`을 추가하고 Mapper XML 탐색 경로를 `application.yml`에 명시했다.
- 좌표 생성은 `ST_MakePoint(longitude, latitude)` 순서를 사용한다.
- `ST_DWithin`으로 반경 후보를 먼저 제한하고 `ST_Distance`로 거리를 반환·오름차순 정렬한다.
- 동일 거리에서는 `p.id ASC`로 결과 순서를 결정적으로 유지한다.
- 활성 장소와 활성 장소 유형만 조회하며 category 목록은 `<foreach>`와 `#{}` 바인딩으로 적용한다.
- `${}` 문자열 치환은 사용하지 않았다.
- `NearbyPlaceSearchService`는 검증된 조건을 Mapper에 전달하고 읽기 전용 결과를 반환한다.

### 작업 단위 4: 테스트 및 개발 데이터

- Testcontainers 의존성을 추가하고 `postgis/postgis:17-3.5` 실제 이미지 기반 통합 테스트를 구성했다.
- `places-test-data.sql`은 서울 기준점과 `ST_Project`를 사용해 0m, 100m, 500m, 1km 경계, 반경 밖 장소를 결정적으로 만든다.
- 통합 테스트 12건으로 PostGIS·Flyway·테이블·geography 메타데이터·GiST 실행 계획·기준 유형·반경·거리 정렬·동률 정렬·active/type 필터·limit·제약조건·중복 정책을 검증했다.
- 단위 테스트 11건으로 검색 조건 경계와 잘못된 값, category 정규화, 결과 거리 타입, Service 위임을 검증했다.
- 기존 97건을 포함한 전체 테스트는 총 120건이다.
- `scripts/dev/seed_places.sql`은 production migration과 분리했고 `(source, external_place_id)` 기준 upsert로 반복 실행 가능하게 만들었다.

### 작업 단위 5: 기존 테스트 격리와 문서

- DataSource 자동 설정을 의도적으로 제외하는 기존 `RestPlaceApplicationTests`에는 `PlaceMapper` mock만 추가해 새 Service와 기존 경량 context 테스트를 분리했다.
- `README.md`에 장소 스키마, geography 선택 이유, 좌표 순서, 반경·거리 단위, seed 실행법, Testcontainers 요구사항, Phase 4 범위와 Phase 5 미구현 항목을 기록했다.
- `DECISIONS.md`에 ADR-012를 추가해 geography, GiST/ST_DWithin, 거리 정렬, 기준 유형, nullable 외부 ID 중복, seed 분리, XML 바인딩 정책을 기록했다.

### 자동 테스트 결과

- Windows 호스트 `.\mvnw.cmd test`: 총 120건, 실패 0건, 오류 0건, `BUILD SUCCESS`
- Linux Temurin Java 21 컨테이너 `./mvnw test`: Testcontainers 통합 테스트를 포함해 총 120건, 실패 0건, 오류 0건, `BUILD SUCCESS`
- Java 21 컨테이너에서 sibling Testcontainers가 Windows Docker Engine에 연결하도록 `TESTCONTAINERS_HOST_OVERRIDE=host.docker.internal`을 사용했고, 해당 실행 환경에서 접근할 수 없는 Ryuk만 비활성화했다.

### Docker 및 DB 직접 검증

- `docker compose -f compose.dev.yml up --build --wait`: `app-dev`, `postgis-dev` 모두 healthy
- `/actuator/health`: HTTP 200, 전체 `UP`, `db` component `UP`
- Flyway history: V1, V2, V3 모두 `success=true`
- `place_types`, `places` 테이블과 `geography(Point,4326)` 메타데이터를 직접 확인했다.
- places의 GiST·category·노선/방향·unique index를 직접 확인했다.
- 기준 장소 유형 5개가 모두 활성 상태임을 확인했다.
- 개발 seed를 두 번 실행해 매번 upsert되고 최종 데이터가 2건으로 유지됨을 확인했다.
- 개발 seed 장소를 기준점에서 검색해 0m와 약 397.56m의 meter 거리 결과를 확인했다.
- 검증 후 이번 작업에서 만든 Compose 컨테이너·네트워크·named volume·개발 이미지를 제거했다.

### 가이드 대비 진행 상태와 남은 작업

- 완료: Phase 4 장소 스키마, geography 저장, 공간·일반 index, 기준 유형, MyBatis 반경 검색, 거리 정렬, active/category/limit 필터, 실제 PostGIS 통합 테스트, 개발 seed
- 미진행: 공개 장소 검색 API. Phase 4 원칙에 따라 Controller를 추가하지 않았다.
- Phase 5 이후로 이관: 차량 bearing과 장소 방향 비교, 전방 후보 판정, 방향·유형별 반경 정책, 후보 점수, Routing API, ETA, 추천 API
- 운영 데이터 수집·관리자 CRUD·외부 장소 수집 batch는 이번 Phase 범위가 아니다.
- 관리형 PostgreSQL에서는 Flyway 실행 계정의 PostGIS extension 권한을 배포 전에 별도로 확인해야 한다.
- `PlaceCategory` enum과 `place_types` 기준 코드가 함께 유지되어야 하므로 유형 추가 시 migration과 Java 코드를 같이 변경해야 한다.

### 가이드 대비 진행 상태

- 완료: Phase 0 프로젝트 골격
- 완료: Phase 1 Docker 개발 환경
- 완료: Phase 2 GPS 위치 수신 API와 최근 좌표 버퍼
- 완료: Phase 3의 거리·속도·방향·정차·confidence 계산 및 방향 관측 창 최종 보완
- 완료: Phase 4 장소 데이터 모델 및 PostGIS 반경 검색
- 미진행: Phase 5 이후 모든 Phase

## Phase 4 커밋 전 최소 보완

작업 기준: Claude Code의 Phase 4 검증 결과 중 UTF-8 seed 실행, category null 원소 검증, 안전 상한과 GiST 테스트 한계, `Place`·`NearbyPlace` 역할 기록만 보완했다. 기존 migration, MyBatis 공간 검색, 도메인 구조와 Phase 0~3 코드는 변경하지 않았다.

### 보완 작업 단위 1: Windows PowerShell UTF-8 seed 실행

- README의 PowerShell 명령에 `Get-Content -Raw -Encoding UTF8`을 적용했다.
- SQL 파일 입력 디코딩에는 `-Encoding UTF8`이 필요하고 `$OutputEncoding`만으로는 해결되지 않는다고 기록했다.
- Windows PowerShell이 UTF-8 문자열을 Docker 네이티브 프로세스에 전달하도록 `$OutputEncoding` 설정도 함께 유지했다.
- README 명령을 그대로 두 번 실행한 결과 각각 `INSERT 0 2`였고, `DEV_SAMPLE` 장소 수는 첫 실행 후 2건, 두 번째 실행 후에도 2건이었다.
- 한글 장소명 `개발 샘플 휴게소`, `개발 샘플 졸음쉼터`가 정상 저장됐다.
- 서울 기준 1km 반경 검색에서 두 장소가 반환됐고 거리는 각각 `0.00m`, `397.56m`였다.

### 보완 작업 단위 2: category null 원소 검증

- `categories` 자체가 null이거나 빈 목록이면 기존과 같이 전체 유형 검색을 의미하는 빈 불변 목록으로 정규화한다.
- category 목록 내부에 null 원소가 하나라도 있으면 `IllegalArgumentException("categories must not contain null.")`을 발생시켜 잘못된 값이 SQL로 전달되지 않도록 했다.
- 정상 category의 입력 순서는 유지하고 중복은 제거하며 결과 목록은 외부에서 수정할 수 없다.
- 서울 좌표의 latitude와 longitude를 바꾼 입력은 유효 범위를 벗어난 latitude로 즉시 거부된다는 회귀 테스트를 추가했다.
- `NearbyPlaceSearchConditionTest`는 총 11건이며 실패 0건, 오류 0건이다.

### 보완 작업 단위 3: 공간 검색 결정과 한계 기록

- `MAX_RADIUS_METERS=100000`은 일반 초기 반경이 아니라 대규모 공간 쿼리를 차단하는 100km 절대 안전 상한으로 기록했다.
- `MAX_LIMIT=100`은 기본 후보 수가 아니라 DB 전송량과 Phase 5 후보 필터 전 메모리 사용량을 제한하는 절대 안전 상한으로 기록했다.
- Phase 7은 유형별 단계적 반경과 더 작은 실제 후보 수를 사용하며 두 상한은 운영 데이터 측정 후 조정할 수 있다.
- `enable_seqscan=off` 기반 테스트는 `ST_DWithin` 쿼리의 GiST index 사용 가능성만 검증하며 실제 비용 기반 선택과 운영 성능을 보장하지 않는다고 기록했다.
- 운영에서는 실제 데이터 규모로 `EXPLAIN (ANALYZE, BUFFERS)`를 측정해야 한다.

### 보완 작업 단위 4: Place와 NearbyPlace 역할

- `Place`는 거리와 무관한 기본 장소 도메인 모델이고, `NearbyPlace`는 기본 장소 정보와 `distanceMeters`를 함께 반환하는 반경 검색 read projection으로 정의했다.
- 이번 보완에서는 MyBatis resultMap과 검증 범위를 넓히는 두 모델의 합성 리팩터링을 수행하지 않았다.
- 현재 `Place`를 사용하는 실제 기능 경로가 없고 공통 필드가 중복된다는 점을 기술 부채로 기록했다.
- Phase 5 후보 모델 설계 시 `NearbyPlace`가 `Place`를 조합하도록 바꿀지 재검토한다.
- 모델 사용을 만들기 위한 미사용 CRUD나 `findById`는 추가하지 않았다.

### 최종 자동 테스트 결과

- 호스트 `.\mvnw.cmd test`: 총 123건, 실패 0건, 오류 0건, skip 0건, `BUILD SUCCESS`
- Linux Temurin Java 21 `./mvnw test`: Testcontainers PostGIS 통합 테스트를 포함해 총 123건, 실패 0건, 오류 0건, skip 0건, `BUILD SUCCESS`
- 기존 PostGIS 통합 테스트 12건과 기존 Phase 0~3 테스트가 모두 통과했다.

### 최종 Docker 및 seed 검증

- `docker compose -f compose.dev.yml up --build --wait`: app-dev, postgis-dev 모두 healthy
- `/actuator/health`: HTTP 200, 전체 `UP`, DB component `UP`
- 수정된 README PowerShell seed 명령 2회 성공, 장소 수 2건 유지, 한글 장소명 정상, 1km 반경 검색 정상
- 검증 후 이번 실행에서 생성한 Compose 컨테이너·네트워크·named volume·로컬 개발 이미지만 제거했다.

### 남은 기술 부채

- 소량 fixture와 `enable_seqscan=off`를 사용하는 GiST 테스트는 운영 실행 계획이나 성능을 보장하지 않는다.
- 현재 `Place`는 실제 기능 경로에서 사용되지 않고 `NearbyPlace`와 기본 필드가 중복된다. Phase 5 후보 모델 설계 시 합성 여부를 재검토한다.
- 관리형 PostgreSQL의 PostGIS extension 권한, 실데이터 분포에 따른 반경·limit 상한과 공간 실행 계획은 배포 전에 검증해야 한다.

## Phase 4.5 한국도로공사 실데이터 수집·정규화·PostGIS 적재

작업 기준: Phase 4 스키마와 반경 검색을 그대로 사용해 한국도로공사 공식 OpenAPI의 휴게소 위치를 수동 수집·정규화·upsert하는 경로만 추가했다. Phase 5 방향 후보 필터, 추천, Routing, ETA, 공개 sync Controller, Scheduler 및 삭제·비활성화는 구현하지 않았다.

### 시작 상태 확인

- 브랜치는 `feature/backend-mvp`였다.
- 요청에는 Phase 4가 커밋되고 working tree가 clean하다고 적혀 있었지만 실제 HEAD에는 Phase 0~3과 README 보완까지만 있었고 Phase 4 변경은 아직 미커밋 상태였다.
- 기존 Phase 4 변경은 삭제하거나 되돌리지 않고 그 위에 Phase 4.5를 추가했다.
- 기존 migration은 V1~V3이며 수정하지 않았고 새 migration도 추가하지 않았다.
- `places`의 `(source, external_place_id)` 유일성, non-null name/category/geom, geography(Point,4326), 방향·부가정보 컬럼과 Phase 4 MyBatis mapper 설정을 확인했다.
- `.env`는 없었고 `.env`, API key 및 비밀값 ignore 정책을 확인했다.

### 작업 단위 1: 공식 명세 및 실응답 확인

- 공식 데이터포털 `한국도로공사_고속도로 출입시설 위치정보`와 연결된 OpenOASIS API ID 0122, 공식 활용 가이드 16~18쪽을 확인했다.
- 선택 API는 `휴게소 위치 조회`, 제공 기관은 한국도로공사, 경로는 `/openapi/locationinfo/locationinfoRest`, method는 GET이다.
- 필수 query는 `key`, `type`이고 실제 응답으로 `pageNo`, `numOfRows` 페이지 query를 확인했다.
- 공식 문서의 `unitName`, `routeName`, `xValue`, `yValue`와 live 응답의 `count`, `list`, `pageNo`, `numOfRows`, `pageSize`, `message`, `code`, `unitCode`, `routeNo`, `stdRestCd`, `serviceAreaCode`를 확인했다.
- `xValue`는 WGS84 longitude, `yValue`는 latitude이고 `serviceAreaCode`를 공식 외부 ID로 사용할 수 있음을 실응답으로 검증했다.
- 이 API는 휴게소 전용이며 시설 유형과 방향 필드를 제공하지 않는다. 따라서 live category는 `REST_AREA`, 방향과 도로변 힌트는 `UNKNOWN`으로 저장하고 휴게소명 괄호 속 목적지를 추측하지 않는다.
- 공식 문서에는 고정 호출 제한 수치가 없어 공급자 정책을 따르며, 코드에서는 page 상한과 제한된 재시도로 호출량을 보호한다.

### 작업 단위 2: Provider, Client 및 정규화

- `PlaceDataProvider`와 `PlaceDataBatch`로 외부 공급자 경계를 만들고 한국도로공사 DTO가 내부 장소 모델로 직접 역직렬화되지 않게 했다.
- `KoreaExpresswayApiClient`는 Spring `RestClient`와 공식 query를 사용하며 connect/read timeout, HTTP 상태, 응답 내부 `code`, 빈 응답, malformed JSON, 인증, 429, 5xx를 구조화 오류로 변환한다.
- 네트워크·429·5xx는 최초 호출 뒤 최대 2회 exponential backoff로 재시도하고 `Retry-After`를 최대 30초까지 존중한다. 영구 4xx는 재시도하지 않는다.
- API key는 `KOREA_EXPRESSWAY_API_KEY`로만 주입하며 properties·로그·예외에는 값이나 인증 query가 포함된 URL을 출력하지 않는다.
- 총 건수, 총 페이지 수, 현재 페이지, 누적 수집 수와 빈 목록을 함께 사용해 종료한다. 요청 page size보다 실제 응답이 짧아도 공식 총 페이지가 남아 있으면 계속 수집하며, 동일 페이지 반복과 max page 초과를 실패시킨다.
- 문자열 trim·연속 공백 축소·빈 문자열 null 변환, 필수 이름·공식 ID 검증, 유한 WGS84 범위와 `(0,0)` 제외를 적용했다.
- 정규화 결과는 이름·ID·좌표·category별 제외 건수와 불명확 방향 수를 집계하며 한 레코드 오류로 전체 수집을 실패시키지 않는다.

### 작업 단위 3: Batch upsert와 수동 명령

- `PlaceUpsertCandidate`, `PlaceBatchUpsertWriter`, `PlaceUpsertMapper`와 multi-row `PlaceUpsertMapper.xml`을 추가했다.
- 기본 200건 chunk를 transaction 단위로 쓰고 `ON CONFLICT (source, external_place_id)`에서 실제 값이 바뀐 행만 갱신한다.
- `RETURNING external_place_id, (xmax = 0)` 결과로 insert/update를 구분하고 결과가 없는 행은 unchanged로 집계한다.
- PostGIS 좌표는 `ST_MakePoint(longitude, latitude)` 순서를 사용하고 active=true로 적재한다.
- 원격 응답에서 사라진 장소 삭제, source truncate, 기존 장소 비활성화는 하지 않는다.
- `PlaceSyncService`는 응답 내 공식 ID 중복을 제거하고 dry-run에서는 writer를 호출하지 않는다. 결과에는 시작·종료 시각, 성공·실패 사유, 페이지·수집·정규화·insert·update·unchanged·제외·중복·실패 통계를 포함한다.
- `PlaceSyncCommand`는 일반 기동에서 아무 작업도 하지 않으며 `KOREA_EXPRESSWAY_SYNC_ENABLED=true`와 `--sync-korea-expressway`를 함께 요구한다. `--dry-run`으로 DB 쓰기를 생략한다.
- 동기화 시작, 페이지 요청·수집, 정규화, chunk upsert, 최종 결과와 소요 시간을 민감값 없이 기록한다.

### 작업 단위 4: 설정과 문서

- `application.yml`, `.env.example`, `compose.dev.yml`에 base URL, 빈 API key, timeout, page, retry, batch 및 enable 환경변수를 추가했다.
- API key가 없는 설정도 정상 bind되며 명시적 sync를 요청한 경우에만 빠르게 실패한다.
- `README.md`에 공식 API 링크, 키 보안, 환경변수, Compose dry-run·실제 sync 명령, 결과 SQL, 지원 유형·좌표·방향 한계, 동시 실행 위험과 upsert-only 정책을 기록했다.
- `DECISIONS.md`에 ADR-013을 추가해 공식 API 선택, Provider 경계, RestClient, key, ID, category·direction·좌표, pagination·retry·batch·dry-run·live 분리 정책을 기록했다.

### 생성 파일

- `place/external`: `PlaceDataProvider`, `PlaceDataBatch`
- `place/external/koreaexpressway`: properties, configuration, API client, provider, normalizer, response DTO 2개, error type·exception
- `place/sync`: upsert candidate·outcome, batch writer, sync result·exception·service·command
- `place/mapper`: `PlaceUpsertMapper`
- `resources/mapper`: `PlaceUpsertMapper.xml`
- 테스트: client, provider, properties, normalizer, sync command·service, writer PostGIS, 실제 HTTP-to-PostGIS 종단 간 통합 테스트

### 자동 테스트 결과

- Phase 4.5 테스트 35건을 추가했다: client 8, pagination/provider 9, normalizer 6, properties 2, command 4, sync service 3, batch PostGIS 2, 실제 HTTP-to-PostGIS 1.
- client 테스트는 공식 query·JSON parsing·내부 인증 오류·키 미노출·빈 응답·bounded 5xx retry·429·timeout·malformed JSON을 검증한다.
- provider 테스트는 단일·다중·짧은 마지막·빈 마지막·총 건수 불일치·공식 총 페이지·반복 페이지·max page·응답 내 중복을 검증한다.
- normalizer 테스트는 REST_AREA·DROWSINESS_SHELTER·PARKING 매핑, 카페·편의점 제외, 명시 방향과 불명확 방향, 이름·ID·좌표·NaN·Infinity·(0,0)를 검증한다.
- PostGIS writer 테스트는 insert·unchanged·이름·좌표 update, 단일 ID 유지, Phase 4 반경 검색, chunk rollback을 검증한다.
- 종단 간 테스트는 로컬 실제 HTTP server → RestClient → normalizer → sync → MyBatis → PostGIS 17-3.5 → Phase 4 반경 검색을 통과한다. 2페이지, 좌표 오류 제외, 응답 내 중복, 다른 source 보존, 두 번째 sync 이름·좌표 갱신과 장소 수 유지를 검증한다.
- Windows 호스트 `.\mvnw.cmd test`: 총 158건, 실패 0건, 오류 0건, skip 0건, `BUILD SUCCESS` (호스트 JDK 25.0.3).
- Linux Temurin Java 21.0.11 `./mvnw test`: 총 158건, 실패 0건, 오류 0건, skip 0건, `BUILD SUCCESS`.

### live API와 실데이터 검증

- 검증 시각: 2026-07-30 10:09~10:12 KST.
- OpenOASIS 인증키가 환경에 존재함만 확인했고 값은 출력·문서화·저장하지 않았다. 제공된 공공데이터포털 키는 선택 API에 필요하지 않아 사용하지 않았다.
- 소량 2페이지 호출로 `pageNo`, `numOfRows`, `count`, 총 페이지와 실제 WGS84 필드를 먼저 확인했다.
- 첫 dry-run에서 요청 100건보다 99건만 반환된 페이지를 마지막으로 오인하는 문제를 발견했다. 공식 `pageSize` 총 페이지를 우선하는 종료 조건과 회귀 테스트로 보완했다.
- 보완 후 dry-run: 3페이지, 원본 203건, 정규화 203건, 제외·좌표 오류·중복 0건, DB 변경 0건.
- 첫 실제 sync: 3페이지, 원본·정규화 203건, insert 203, update 0, unchanged 0, 제외·실패 0.
- 두 번째 실제 sync: insert 0, update 0, unchanged 203, 최종 203건, 외부 ID 중복 0건.
- 실제 DB는 `REST_AREA` 203건, 방향 `UNKNOWN` 203건, active 203건, 한국 범위 밖 좌표 0건이었다.
- 샘플은 서울만남(부산), 죽전(서울), 기흥(부산), 안성(서울), 안성(부산) 휴게소이며 공식 ID와 WGS84 좌표를 확인했다.
- 서울만남(부산)휴게소 기준 반경 결과는 1km 1건, 5km 1건, 20km 7건이었다. 거리순 첫 결과는 기준점 0m이고 이후 약 7.59km, 11.10km, 15.16km 순이었다.

### Docker 및 범위 검증

- API key가 없는 새 환경에서 `docker compose -f compose.dev.yml up --build --wait`에 성공했다.
- `app-dev`, `postgis-dev` 모두 healthy, Actuator 전체 `UP`, DB component `UP`, Flyway V1~V3 `success=true`였다.
- 일반 기동 뒤 `KOREA_EXPRESSWAY` 장소는 0건이어서 자동 sync가 실행되지 않았음을 확인했다.
- 새 Flyway migration, Controller, Scheduler, Phase 5 방향 필터·점수·추천 코드는 추가하지 않았다.
- `git diff --check`는 exit 0이고 trailing whitespace가 없었다.
- 실제 `.env`는 없고 제공된 두 API key와 검증용 DB 비밀번호의 backend 파일 literal 일치 건수는 모두 0이었다. 인증 query를 포함한 URL도 문서에 없었다.
- 변경은 모두 `backend/` 아래이며 검증 후 Compose 컨테이너·네트워크·named volume·개발 이미지와 Java 21 테스트 volume을 제거했다.

### 남은 문제와 기술 부채

- 선택 API는 휴게소만 제공하므로 졸음쉼터·고속도로 주차 시설의 live 적재에는 별도의 공식 좌표·ID 데이터셋과 검증된 join key가 필요하다.
- 방향 필드가 없어 모든 live 행은 UNKNOWN이다. 휴게소명 목적지 표기를 UP/DOWN으로 추측하지 않았으며 공식 노선 방향 매핑 데이터가 필요하다.
- 공급자가 요청 page size와 다른 행 수를 반환한 live 사례가 있어 총 페이지·총 건수 방어 로직을 유지해야 한다.
- 동시에 여러 수동 sync가 실행되면 유일 제약은 중복 행을 막지만 API 호출량과 DB 쓰기 부하는 중복된다. 분산 잠금과 Scheduler는 후속 설계가 필요하다.
- API에서 사라진 장소를 처리할 `last_seen`, 전체 성공 스냅샷, 삭제·비활성화 정책은 아직 없다.

## Phase 4·4.5 커밋 전 최종 보완

작업 기준: Phase 4와 Phase 4.5의 미커밋 변경을 유지한 채 Claude Code 최종 검증에서 지적된 일회성 sync 종료 코드, 휴게소 전용 정규화 의미, 실제 소켓 검증, 다중 Provider 확장 경계를 최소 범위로 보완했다. Phase 0~3, V1~V3 migration, Phase 4 공간 검색 계약과 Phase 5 이후 기능은 변경하지 않았다.

### 작업 단위 1: 서버와 일회성 sync 실행 경로 분리

- executable JAR 이름을 `target/restplace.jar`로 고정했다.
- 일반 인자에서는 기존 Spring Boot 웹 서버를 그대로 기동하고 `System.exit`를 호출하지 않는다.
- `--sync-korea-expressway`가 있을 때만 `PlaceSyncCliLauncher`가 non-web context를 열고 DevTools restart 없이 sync를 한 번 실행한 뒤 context를 닫는다.
- 성공은 exit 0, API key 누락·sync 비활성·외부 API·DB 연결·DB upsert·내부 실패는 비밀값 없는 단계명과 함께 exit 1로 종료한다.
- 공식 sync 명령을 `spring-boot:run`에서 executable JAR 실행으로 바꾸고 DevTools 경로가 종료 코드를 전파하지 못하는 이유를 README에 기록했다.

### 작업 단위 2: Provider registry와 휴게소 전용 정규화

- `PlaceDataProvider`의 식별 메서드를 `providerCode()`로 명확히 하고 `PlaceDataProviderRegistry`가 `List<PlaceDataProvider>`를 받아 code로 선택하도록 변경했다.
- 단일·복수 Provider 등록, 실제 Spring context의 두 Provider bean, 중복·빈·알 수 없는 code 실패를 검증했다.
- 한국도로공사 선택 endpoint가 휴게소 전용이라는 계약에 따라 category는 `REST_AREA`, 방향과 도로변 힌트는 `UNKNOWN`으로 직접 정규화한다.
- 응답에 없는 유형·방향을 이름으로 추론하거나 테스트 전용 범용 분기를 유지하지 않는다. 이 Provider의 `unknownCategoryCount`와 `unsupportedDirectionCount`가 항상 0일 수 있다는 관측 한계를 README와 ADR에 기록했다.
- `serviceAreaCode`, `routeNo`, `unitName`, 좌표 필드의 사용과 `unitCode`, `stdRestCd`, `routeName`을 현재 적재에 사용하지 않는 이유를 ADR에 기록했다.

### 작업 단위 3: 실제 HTTP 소켓 회귀 테스트

- JDK 로컬 `HttpServer`와 실제 소켓을 사용하는 client 테스트 7건을 추가했다.
- `application/json` 역직렬화, JSON 본문을 가진 `text/plain` 거부, 실제 read timeout, 429 `Retry-After`, 제한된 500 재시도, malformed JSON, 실제 URI에 key가 있어도 예외에 노출되지 않는 계약을 검증했다.
- live 응답의 Content-Type은 `application/json; charset=utf-8`이었다. JSON 호환 Content-Type만 허용하고 공급자 계약 위반을 조용히 보정하지 않는 정책을 ADR에 기록했다.
- 동기 호출과 timeout 요구만 있는 현재 범위에서 추가 client 의존성이 없는 `SimpleClientHttpRequestFactory`를 선택한 근거를 기록했다.

### 작업 단위 4: 종료 코드 실프로세스 검증

- API key 없이 명시적 sync 실행: `missing-api-key`, Docker exit 1.
- 접근할 수 없는 외부 endpoint로 실행: `external-api-REMOTE_SERVER_ERROR`, Docker exit 1.
- 잘못된 DB host로 실행: `database-connection`, Docker exit 1.
- 실제 API dry-run: Docker exit 0, 3페이지, 원본 203건, 정규화 203건, DB 변경 0건.
- 실제 첫 sync: Docker exit 0, insert 203, update 0, unchanged 0.
- 실제 두 번째 sync: Docker exit 0, insert 0, update 0, unchanged 203.
- DB chunk upsert 예외와 인증 오류도 launcher 단위 테스트에서 exit 1 경로로 검증했다. 실제 비밀값은 프로세스 환경변수로만 전달하고 파일이나 로그에 남기지 않았다.

### 작업 단위 5: 전체 자동 테스트와 Docker 검증

- 기존 158건을 유지하고 registry 6건, CLI launcher 10건, 실제 소켓 7건을 추가해 총 181건으로 확장했다.
- Windows 호스트 JDK 25.0.3 `.\mvnw.cmd test`: 총 181건, 실패 0건, 오류 0건, skip 0건, `BUILD SUCCESS`.
- Linux Temurin Java 21.0.11 `./mvnw test`: Testcontainers PostGIS 통합 테스트를 포함해 총 181건, 실패 0건, 오류 0건, skip 0건, `BUILD SUCCESS`.
- API key가 없는 Compose 일반 기동에서 app과 db가 healthy이고 Actuator 전체와 DB component가 `UP`이며 자동 sync 로그가 0건임을 확인했다.
- 실제 DB의 `KOREA_EXPRESSWAY` 장소는 203건, 외부 ID 중복과 한국 좌표 범위 밖 행은 0건이고 1km·5km·20km 반경 결과는 각각 1·1·7건이었다.

### 작업 단위 6: 데이터 볼륨과 커밋 경계

- 이 최종 검증 시작 시 기존 `restplace` Compose container와 volume은 없었다.
- live sync가 만든 `restplace-dev_postgis-data`에 한국도로공사 장소 203건을 유지했다.
- 검증 종료에는 `docker compose -f compose.dev.yml down`만 사용하고 `down -v`는 실행하지 않았다. 컨테이너와 네트워크를 제거한 뒤 PostGIS만 재기동해 `KOREA_EXPRESSWAY` 203건이 그대로 유지됨을 확인하고 다시 `down`했다.
- Phase 4와 Phase 4.5를 각각 검토 가능한 커밋으로 나눌 수 있도록 전용 파일과 공유 파일의 hunk 경계를 최종 보고에 제시한다. 이번 작업에서는 `git add`, `git commit`, `git push`를 실행하지 않는다.

### 남은 문제와 기술 부채

- 둘 이상의 실제 sync를 동시에 실행하지 않도록 운영 자동화 전에 PostgreSQL advisory lock 또는 분산 lock이 필요하다.
- 다른 Provider가 추가되면 한국도로공사 설정에 묶여 있는 batch size를 Provider별 write policy로 분리해야 한다.
- 공급자가 JSON을 JSON 호환 Content-Type 없이 반환하도록 사양을 바꾸면 현재 strict 정책은 실패한다. 허용 범위를 넓히기 전에 공식 응답 계약을 다시 확인해야 한다.
- `Place`와 `NearbyPlace`의 기본 필드 중복, 운영 실행 계획 측정, 삭제·비활성화·`last_seen` 정책은 기존 Phase 4·4.5 기술 부채로 남는다.

## Phase 5. 방향·거리·장소 유형 기반 후보 축소

작업 기준: `feature/backend-mvp`, HEAD `bf4aa79 feat(backend): add PostGIS place search and Expressway sync`. 작업 시작 시 tracked·untracked 변경이 없었고 upstream 대비 ahead/behind는 `0/0`이었다. Phase 4.5에서 적재한 한국도로공사 휴게소 203건이 `restplace-dev_postgis-data` named volume에 유지된 상태를 확인하고 Phase 5 검증에 재사용했다.

### 작업 단위 1: 동일 GPS snapshot 기반 주행 문맥

- `CurrentDrivingContext`를 추가해 최신 유효 위치와 `DrivingState`를 하나의 값으로 묶었다.
- `DrivingStateService.currentContext()`는 GPS 버퍼의 immutable snapshot을 정확히 한 번 얻고, 그 안에서 기존 품질 정책을 통과한 최신 위치와 주행 상태를 함께 계산한다.
- 기존 `currentState()` 공개 동작은 `currentContext().drivingState()`로 위임해 유지했다.
- `BearingCalculator`에 위도·경도 값 overload를 추가하고 기존 GPS 좌표 overload가 이를 호출하도록 해 후보 방향 계산과 주행 상태 계산이 같은 공식을 사용하게 했다.

### 작업 단위 2: 후보 설정과 정책

- `CandidateSelectionProperties`와 설정 bean을 추가했다.
- 기본값은 검색 반경 20km, DB 검색 상한 100개, routing 전달 상한 15개, 거리 가중치 30, 방향 가중치 20, 동일 위치 판정 1m다.
- 유형 기본 점수는 졸음쉼터 50, 휴게소 45, 주차장 30, 카페 15, 편의점 10이다. 모든 유형에 값이 있는지, 값과 가중치가 유한·비음수인지, routing 상한이 검색 상한 이하인지 검증한다.
- `.env.example`, `compose.dev.yml`, `application.yml`에 같은 설정의 환경변수 계약을 추가했다. 실제 비밀값은 추가하지 않았다.
- `DirectionPolicy`는 최소 방위각 차이를 `0..180도`로 정규화하고 `FORWARD 0..60`, `SIDE 60..120`, `REAR 120..180`으로 분류한다. 방향 기여도는 `weight * cos(angle) * confidence`다.
- `READY`가 아니거나 정차·bearing 없음이면 방향은 `UNKNOWN`이고 기여도는 0이다. 1m 이내 후보와 confidence 0도 정확히 0으로 처리한다.
- `PlaceTypePriorityPolicy`는 장소 유형 우선순위를, `CandidateRankingPolicy`는 거리 기여도와 합산 점수를 담당한다.

### 작업 단위 3: 후보 도메인과 서비스

- `PreRoutingPlaceCandidate`는 Phase 4의 `NearbyPlace`를 감싸고 유형·거리·방향 점수와 합계를 보존한다. 장소 필드를 다시 복제하지 않는다.
- `CandidateSelectionResult`는 `SELECTED`, `NO_LOCATION`, `NO_CANDIDATES` 상태와 원본·선택 후보 수를 반환하며 후보 목록을 불변으로 보관한다.
- `CandidateSelectionService`는 주행 문맥을 한 번 얻고, 위치가 없으면 DB를 호출하지 않는다.
- 위치가 있으면 Phase 4의 반경 검색을 정확히 한 번 호출해 최대 100개를 얻고 전체 후보를 평가한다.
- 정렬은 합계 내림차순, 거리 오름차순, 유형 점수 내림차순, ID 오름차순이며 최대 15개를 남긴다. REAR 후보도 제거하지 않는다.
- 전체 정렬의 시간 복잡도는 `O(N log N)`, 후보 메모리는 `O(N)`이고 설정상 기본 `N <= 100`이다.
- Controller, 신규 API, routing client, ETA·우회시간, 최종 추천 점수, Flyway migration은 추가하지 않았다.

### 작업 단위 4: 자동 테스트

- Phase 5 테스트 43건을 추가해 설정 기본값·부분 override·유효성, 유형 우선순위, 각도 정규화와 모든 band 경계, 0/360도 wrap-around, confidence 축소, 정차·수집 중·bearing 없음, 동일 위치를 검증했다.
- 거리·유형·방향 합산과 후방 후보 보존, 결정적 tie-break, 검색 100개에서 routing 15개 축소, 위치 없음·빈 DB 결과, Phase 4 검색 1회 호출을 검증했다.
- PostGIS Testcontainers 통합 테스트 3건은 실제 `ST_Project`로 만든 전방·측면·후방 후보와 보충 후보를 사용했다. 동일 거리에서 `FORWARD > SIDE > REAR`, 가까운 후방 후보 보존, confidence 0의 거리 기반 순위, 위도·경도 순서와 meter 단위, 원본 26개에서 선택 15개를 확인했다.
- 기존 `DrivingStateServiceTest`에는 `currentContext()`가 버퍼 snapshot을 한 번만 읽고 최신 유효 위치와 동일 snapshot의 상태를 반환하는 회귀 테스트를 추가했다.
- Windows 호스트 JDK 25.0.3 전체 테스트: 총 224건, 실패 0, 오류 0, skip 0, `BUILD SUCCESS`.
- 첫 Java 21 컨테이너 내부 실행은 Docker socket에 접근하지 못해 Testcontainers 4건이 오류가 났다. 테스트를 skip하거나 결과를 성공으로 간주하지 않았다.
- 호스트의 Temurin Java 21.0.11로 Testcontainers를 포함한 전체 테스트를 다시 실행해 총 224건, 실패 0, 오류 0, skip 0, `BUILD SUCCESS`를 확인했다.

### 작업 단위 5: 기존 실데이터와 Docker 실측

- 기존 named volume의 `KOREA_EXPRESSWAY` 휴게소 203건을 변경하지 않고 임시 read-only 검증 계정으로 실제 `CandidateSelectionService`를 호출했다.
- 서울만남(부산) 인근 반경 20km에서 실제 Phase 4 검색 결과는 7건이었다. bearing 90·180·270도에서 모두 7건이 유지됐고 최대 15개 제한을 만족했다.
- bearing 90도 선택 ID 순서는 `[1, 193, 34, 119, 2, 192, 69]`, 180도는 `[192, 34, 1, 2, 69, 193, 119]`, 270도는 `[1, 192, 69, 34, 2, 193, 119]`로 방향에 따라 순위가 바뀌었다.
- 세 시나리오 전체에서 REAR 후보가 존재하고도 결과에 남았으며, 저장된 `highway_direction=UNKNOWN`을 필터로 사용하지 않았다.
- confidence 0.2의 방향 기여도 절댓값 합은 `14.860138`이었고 동일 조건의 confidence 1.0 환산값 `74.30069`의 정확히 20%였다.
- 검증용 DB 계정과 임시 Java harness는 종료 후 삭제했다. 장소 행과 named volume은 보존했다.
- `docker compose -f compose.dev.yml up --build --wait`가 성공했고 app·db 모두 healthy, Actuator 전체와 DB component가 `UP`, 자동 sync 로그 0건, 저장된 휴게소 203건을 확인했다.
- 종료에는 `docker compose -f compose.dev.yml down`만 사용했고 `down -v`는 실행하지 않았다.

### 생성·수정 파일

- 수정: `.env.example`, `compose.dev.yml`, `application.yml`
- 수정: `BearingCalculator`, `DrivingStateService`, `DrivingStateServiceTest`
- 생성: `CurrentDrivingContext`
- 생성: `recommendation/candidate/config`의 설정 2개
- 생성: `recommendation/candidate/domain`의 결과·상태·방향·후보 모델 4개
- 생성: `recommendation/candidate/policy`의 방향·유형·순위 정책 3개
- 생성: `recommendation/candidate/service/CandidateSelectionService`
- 생성: Phase 5 설정·정책·서비스·PostGIS 통합 테스트와 공용 test fixture, `candidate-selection-test-data.sql`
- 수정: `README.md`, `docs/DECISIONS.md`, `docs/LOG.md`

### 남은 문제와 다음 Phase 경계

- 직선 방위각은 도로 접근 가능성, 중앙분리대, 진출입로, 실제 우회 거리와 ETA를 알 수 없다. Phase 6에서 routing API로 최대 15개 후보의 실제 경로를 계산해야 한다.
- 현재 한국도로공사 장소 방향은 모두 `UNKNOWN`이다. 원본 방향 데이터가 확보되면 기하 방향과 도로 방향을 결합하는 별도 정책을 검토한다.
- 후보 수와 가중치는 실주행 데이터로 보정하지 않은 초기값이다. 관측 지표를 확보한 뒤 유형별 반경과 점수를 재조정해야 한다.
- 현재 전체 정렬은 최대 100개에서 충분히 단순하지만 검색 상한을 크게 늘리면 bounded heap 또는 DB pre-ranking을 검토한다.

## Phase 5 커밋 전 최소 보완과 Fast-Track 전환

### 작업 단위 1: 방향 적용 결과 의미 정정

- `CandidateSelectionResult`에 `directionContextAvailable`과 `directionAppliedCandidateCount`를 추가했다.
- `directionContextAvailable`은 `DirectionPolicy.isDirectionApplicable(context)`와 같은 주행 컨텍스트 의미다.
- `directionAppliedCandidateCount`는 정렬과 `routingCandidateLimit` 적용 후 최종 후보 중 `directionApplied=true`인 후보 수다.
- 결과의 `directionApplied`는 `directionAppliedCandidateCount > 0`에서 파생하며, record 생성자가 후보 목록의 실제 값과 세 필드의 불변식을 검증한다.
- `NO_LOCATION`은 세 방향 요약값이 모두 false 또는 0이다. `NO_CANDIDATES`는 후보 적용값은 false와 0이지만 주행 방향 컨텍스트 상태는 보존한다.

### 작업 단위 2: 최소 회귀 테스트

- 방향 컨텍스트가 사용 가능하지만 같은 위치 1m 이내 후보만 있을 때 context=true, applied=false, count=0을 검증했다.
- 같은 위치 후보와 전방·후방 후보가 섞이면 선택 3건 중 실제 방향 적용 후보가 2건임을 검증했다.
- 모든 후보에 방향이 적용되면 적용 개수가 선택 개수와 같음을 기존 고신뢰도 테스트에 추가했다.
- `COLLECTING`, stationary, bearing null 대표 경로에서 context=false, applied=false, count=0을 기존 테스트에 고정했다.

### 작업 단위 3: 설정과 운영 문서

- `type-scores`가 Java 기본 맵을 유지한 채 제공된 category만 덮어쓰는 부분 override 정책임을 README와 ADR-014에 기록했다.
- merge 후 항상 참이던 category `containsAll` 검사를 제거하고 최종 점수의 유한·비음수 검증만 유지했다.
- PostgreSQL named volume은 최초 `POSTGRES_PASSWORD`를 내부 사용자 비밀번호로 보존하며 `.env`만 변경해도 자동 변경되지 않는다는 주의와 `ALTER ROLE`, `down`·`down -v` 차이를 README에 추가했다.
- 구현 가이드 최상단에 최초 EC2 기능 초안까지 우선하는 Fast-Track 정책, 최소 품질, 간소화된 검증, BLOCKER/DEFERRED 분류, Phase 6~8 Fast 순서를 추가했다.
- 기존 Phase 8~10은 삭제하지 않고 Post-MVP 운영 단계로 표시했다.
- 수동 실데이터 harness, Routing API, 추천 Controller, EC2 Compose, CI/CD, 신규 migration은 추가하지 않았다.

### 검증 결과

- 관련 테스트 `CandidateSelectionServiceTest`, `CandidateSelectionPropertiesTest`: 18건, 실패 0, 오류 0, skip 0, `BUILD SUCCESS`.
- 전체 `.\mvnw.cmd test`: 226건, 실패 0, 오류 0, skip 0, `BUILD SUCCESS` (호스트 JDK 25.0.3).
- Fast-Track 검증 원칙에 따라 Java 21 이중 전체 테스트, Docker Compose 기동, live 203건 재검증은 반복하지 않았다. 직전 Phase 5 검증 기록은 그대로 유지한다.

### DEFERRED

- 실데이터 수동 검증 harness는 Testcontainers 자동 테스트가 있고 Phase 6에서 입력이 바뀌므로 추가하지 않는다.
- 미사용 `Place` 모델, 미래 다중 Provider 확장, 운영 자동화와 관측성 고도화는 Fast-Track 리뷰 정책에 따라 후속으로 미룬다.

## Phase 6-Fast. 카카오모빌리티 다중 목적지 Routing

### 생성·수정 파일

- 생성: `routing/domain`의 출발지·목적지·경로 추정·batch·후보 결합 모델
- 생성: `routing/port/RouteCalculationPort`
- 생성: `routing/service/CandidateRouteService`
- 생성: `routing/adapter/kakao`의 properties, configuration, client, adapter, 요청·응답 DTO, 오류 타입·예외
- 생성: 도메인·설정·adapter·실제 socket client·service·Phase 5 결합 테스트
- 수정: `.env.example`, `compose.dev.yml`, `application.yml`, `README.md`, `DECISIONS.md`, `LOG.md`

### 요청·응답 정책

- 공식 일반 다중 목적지 API `POST /v1/destinations/directions`를 사용한다.
- Phase 5 후보 중 상위 최대 5개를 `placeId` 기반 key와 `x=longitude`, `y=latitude`로 변환해 한 번 호출한다.
- `result_code=0`의 `distance` meter와 `duration` second를 보존하고 응답 순서가 아닌 key로 후보를 결합한다.
- 일부 목적지의 경로 없음·응답 누락·summary 오류는 후보별 실패로 유지한다. HTTP 요청 전체 실패는 구조화된 내부 예외로 반환한다.
- API 키는 `KAKAO_MOBILITY_REST_API_KEY` 환경변수에서만 읽으며 일반 서버 기동에는 필수가 아니다.

### 테스트와 live smoke

- 관련 자동 테스트 27건: 도메인 3, properties 3, adapter 6, 실제 HTTP socket 9, service 5, Phase 5 결합 1. 최종 실행에서 실패 0, 오류 0, skip 0, `BUILD SUCCESS`.
- 전체 `.\mvnw.cmd test`: 기존 226건과 신규 27건을 합한 253건, 실패 0, 오류 0, skip 0, `BUILD SUCCESS` (호스트 JDK 25.0.3).
- 첫 socket timeout 테스트에서 Spring 예외 cause가 일반 `RestClientException`으로 감싸져 `MALFORMED_RESPONSE`로 분류되는 문제를 발견했다. cause chain의 `SocketTimeoutException`을 확인해 `TIMEOUT`으로 수정한 뒤 통과했다.
- 2026-07-30 KST live smoke는 실제 키를 프로세스 메모리에서만 사용해 목적지 2개를 한 번 호출했다.
- live 결과: `smoke-1`은 `result_code=0`, 7,671m, 1,143s이고 `smoke-2`는 `result_code=0`, 3,845m, 682s였다. key 매핑과 meter·second 단위를 확인했으며 키와 Authorization 값은 출력하거나 저장하지 않았다.

### 남은 BLOCKER

- 관련 테스트, 전체 Maven 회귀, live smoke 기준 BLOCKER 없음.

### DEFERRED

- 다중 Routing Provider, Provider Registry, 자동 retry, 병렬화, Circuit Breaker, Cache, 세밀한 관측성은 Post-MVP로 연기한다.
- ETA 기반 최종 정렬, 상위 3개, 추천 이유와 공개 추천 API는 Phase 7-Fast 범위다.

## Phase 7-Fast. 공개 추천 API

### 생성·수정 파일

- 생성: `recommendation/config`, `domain`, `dto`, `exception`, `service`, `controller`의 Phase 7 설정·결과·공개 API 구현
- 생성: 추천 설정, 서비스 20개 이상 시나리오, MVC 계약, 실제 Phase 3~6 연결 테스트 4개
- 수정: `CandidateSelectionService`의 동일 컨텍스트 입력 오버로드와 `GlobalExceptionHandler`의 routing 503 매핑
- 수정: `.env.example`, `compose.dev.yml`, `application.yml`, `README.md`, `DECISIONS.md`, `LOG.md`

### API와 연결 정책

- `GET /api/v1/driving/recommendations`는 요청 body와 query 없이 현재 GPS 버퍼를 사용한다.
- `DrivingStateService.currentContext()`를 한 번 호출하고 동일 컨텍스트를 Phase 5 후보 선택과 Phase 6 routing에 전달한다. 연결 테스트에서 GPS buffer snapshot 1회, 장소 검색 1회, routing port 1회를 검증했다.
- routing 성공 후보만 ETA, 도로 거리, Phase 5 우선순위, 직선거리, 장소 ID 순으로 정렬해 최대 3개 반환한다. ETA 분은 초 단위를 올림한다.
- `NO_LOCATION`, `NO_CANDIDATES`, `NO_ROUTABLE_CANDIDATES`는 빈 목록과 HTTP 200이다. 후보별 실패는 제외하고 성공 후보를 유지하며 전체 카카오 요청 실패만 공통 `ROUTING_UNAVAILABLE` HTTP 503으로 변환한다.
- 추천 이유는 ETA를 항상 포함하고 실제 방향 적용 전방 후보와 한국도로공사 장소에만 각각 추가한다. Provider 상세 오류와 내부 점수는 공개하지 않는다.

### 테스트와 Docker·curl

- 최종 Windows 전체 `.\mvnw.cmd test`: 288건, 실패 0, 오류 0, skip 0, `BUILD SUCCESS` (JDK 25.0.3).
- 최종 Eclipse Temurin Java 21.0.11 전체 테스트: 288건, 실패 0, 오류 0, skip 0, `BUILD SUCCESS`. PostGIS Testcontainers 테스트를 포함한다.
- `docker compose -f compose.dev.yml up --build --wait` 성공, `app-dev`와 `postgis-dev` healthy, Actuator `status=UP`과 `components.db.status=UP`을 확인했다.
- 유지된 named volume에서 한국도로공사 휴게소 203건을 확인했다. 서울만남휴게소 인근에 4초 동안 동쪽으로 약 35m 이동한 GPS 5개를 입력해 주행 상태 `READY`, bearing 약 90도를 확인했다.
- 실제 추천 호출은 검색 7건, Phase 5 후보 7건, routing 요청 5건, 성공 1건, 실패 4건이었다. 최종 응답은 `READY`, 추천 1건, rank 1, 도로 거리 876m, ETA 180초/3분이었다.
- 카카오 키는 Git 파일에 기록하지 않고 compose 생성 프로세스 환경변수로만 전달했다. 검증 후 `docker compose down`으로 컨테이너와 네트워크만 제거하고 `restplace-dev_postgis-data` volume은 유지했다.

### BLOCKER와 DEFERRED

- 전체 테스트, Docker health, DB 연결, 실데이터 GPS→추천 curl, 비밀값 검사 기준 남은 BLOCKER 없음.
- `ResourceAccessException`의 timeout 외 네트워크 장애 세분화, 다중 Provider, 재시도·Circuit Breaker·Cache, 고급 최종 점수, 다국어와 운영 관측성은 Post-MVP로 연기한다.

## Phase 7 배포 전 최소 안정화

### README와 설정

- ignored `backend/.env` 생성·편집, `DB_PASSWORD`와 `KAKAO_MOBILITY_REST_API_KEY` 입력, 컨테이너 재생성 절차를 README에 추가했다.
- `.env` 수정은 실행 중 컨테이너에 자동 반영되지 않으며 `down` 후 `up --build --wait`로 다시 생성해야 함을 명시했다. 키 확인은 값이 아닌 존재 여부만 출력한다.
- `docker compose down -v`는 PostGIS named volume과 실제 장소 데이터를 삭제하므로 일반 개발 절차에서 금지했다.
- live A/B 결과를 근거로 Java properties, YAML, Compose, `.env.example`, README와 관련 테스트의 기본 radius를 5,000m에서 10,000m로 변경했다.

### 동일 후보 live A/B

- 공식 일반 다중 목적지 API `/v1/destinations/directions`의 radius 최대 10,000m를 확인했다.
- 입력은 서울만남휴게소 인근 동일 GPS 5개, 최종 위치 `(37.459939, 127.040100)`, bearing 약 90도, 동일 Phase 5 후보 순서 `1, 193, 34, 119, 192`, 목적지 최대 5개, `priority=TIME`으로 고정했다.

| placeId | 장소명 | 직선거리(m) | 방향 | 5km code/결과 | 5km 도로거리/ETA | 10km code/결과 | 10km 도로거리/ETA |
|---:|---|---:|---|---|---|---|---|
| 1 | 서울만남(부산)휴게소 | 213.57 | FORWARD | 0 / 성공 | 876m / 190s | 0 / 성공 | 876m / 190s |
| 193 | 서하남행복드림쉼터 | 15,379.13 | FORWARD | 304 / 실패 | - | 304 / 실패 | - |
| 34 | 서울하이패스센터쉼터 | 11,205.29 | SIDE | 304 / 실패 | - | 304 / 실패 | - |
| 119 | 하남드림휴게소 | 16,696.57 | FORWARD | 304 / 실패 | - | 304 / 실패 | - |
| 192 | 의왕(일산)휴게소 | 7,545.17 | SIDE | 304 / 실패 | - | 0 / 성공 | 18,795m / 1,135s |

- 5,000m 성공 1개, 10,000m 성공 2개로 공식 상한 내 radius 확대가 실제 추천 후보를 증가시켰다. API 키와 Authorization 값은 출력하거나 기록하지 않았다.

### 자동 테스트

- 최종 `.\mvnw.cmd test`: 288건, 실패 0, 오류 0, skip 0, `BUILD SUCCESS` (호스트 JDK 25.0.3).
- 기본 properties 바인딩과 Adapter HTTP 요청의 radius가 10,000m인지 검증하며 10,001m 거부 테스트를 유지한다.

### DEFERRED

- 10,000m에서도 세 후보는 경로가 없어 Phase 5 20km 공간 후보와 Routing radius의 관계를 실주행 데이터로 추가 검증한다.
- 후보별 개별 Routing, 자동 반경 확대, 재시도, 다른 Provider와 Phase 5 재설계는 도입하지 않는다.
- 공개 API envelope 통합은 최초 EC2 기능 초안 이후 결정한다.
- 다중 Routing Provider 도입 전에 카카오 전용 예외를 provider-neutral routing exception으로 변경한다.

## Phase 7 Routing 후보 반경 안정화

### 문제와 변경

- 기존에는 Phase 5 후보에 최대 목적지 수를 먼저 적용해, 카카오 radius 밖 후보가 최대 5개 슬롯을 차지하고 반경 안의 후순위 후보를 밀어낼 수 있었다.
- `CandidateRouteService`에서 `straightDistanceMeters <= KakaoMobilityRoutingProperties.radiusMeters()`를 먼저 적용하고, Phase 5 순서를 유지한 채 그 결과의 선두 최대 `maxDestinations`개만 한 번의 Routing 요청으로 전달한다.
- 필터 결과가 비면 Routing port를 호출하지 않고 요청·성공·실패 수가 모두 0인 결과를 반환한다. Phase 7은 이를 `NO_ROUTABLE_CANDIDATES`, HTTP 200 정상 빈 결과로 처리한다.
- A/B 표본은 직선거리와 radius의 대소관계에 따라 성공 여부가 나뉘었다. 다만 반대편 차로, 진입점 보정과 실제 경로 부재 가능성까지 부정하지 않는다.

### 회귀 테스트

- 15·16·12·4·6·8km 순서에서 반경 안의 4·6·8km만 요청하고 port를 한 번 호출하는지 검증한다.
- 9,999.9m와 10,000m는 포함하고 10,000m 초과는 제외하는 경계를 검증한다.
- 전부 반경 밖이면 port 호출 0회, routing count 0건, `NO_ROUTABLE_CANDIDATES` 정상 빈 결과인지 검증한다.
- 반경 안 후보 7개는 기존 순서의 선두 5개만 요청하고, 8·3·9km 입력 순서도 그대로 유지하는지 검증한다.
- 기존 목적지별 부분 실패 시 성공 후보 보존 테스트를 유지한다.
- 최종 `.\mvnw.cmd test`: 293건, 실패 0, 오류 0, skip 0, `BUILD SUCCESS` (호스트 JDK 25.0.3).

## Phase 8A-Fast. EC2 수동 배포 저장소 준비

### 생성·수정 파일

- 생성: `compose.ec2-draft.yml`, `.env.ec2.example`
- 생성: `scripts/ec2/deploy.sh`, `verify.sh`, `sync-places.sh`
- 생성: `docs/EC2_DRAFT_DEPLOYMENT.md`
- 수정: production `Dockerfile`에 Actuator healthcheck용 curl 설치
- 수정: `.gitignore`의 EC2 예시 파일 추적 예외, `.gitattributes`의 shell script LF 규칙
- 수정: `README.md` 배포 문서 링크, `DECISIONS.md` ADR-018, 이 LOG

### Compose와 실행 정책

- 단일 EC2에서 app과 PostGIS를 Compose로 실행하고 app 8080만 publish한다. DB 5432는 publish하지 않으며 `postgis-data` named volume을 사용한다.
- app과 PostGIS는 healthcheck와 `restart: unless-stopped`를 사용한다. app은 PostGIS healthy 이후 시작하고 Flyway migration을 수행한다.
- 일반 `up`에서는 장소 sync를 실행하지 않는다. `place-sync`는 명시적으로 호출하는 profile 기반 one-shot service이며 기존 packaged JAR CLI의 종료 코드를 보존한다.
- `.env`의 DB 비밀번호와 두 외부 API 키는 값이 아닌 configured 여부만 스크립트에서 확인한다.
- EC2 예시와 Compose에 `KAKAO_MOBILITY_BASE_URL`을 명시해 실제 `.env`에서 카카오 host와 REST API 키를 함께 확인할 수 있게 했다. 실제 ignored `.env`의 비밀값은 사용자가 직접 입력한다.

### 검증 결과

- `.\mvnw.cmd test`: 293건, 실패 0, 오류 0, skip 0, `BUILD SUCCESS` (호스트 JDK 25.0.3).
- `.env.ec2.example`로 기본 Compose와 `tools` profile을 모두 렌더링했다. 기본 서비스는 app·postgis이고 profile 포함 시 place-sync가 추가되며 config 오류가 없었다.
- Git Bash `bash -n`으로 세 shell script의 문법을 확인했다. 세 파일 모두 CR byte 0으로 LF 줄바꿈을 확인했다.
- 격리 project `restplace-ec2-verify`, host port 18080, 검증용 프로세스 환경변수로 local Compose smoke를 수행했다. app·postgis healthy, Actuator와 DB component `UP`, Flyway success rank 3, 추천 `NO_LOCATION`·0건을 확인했다.
- app runtime은 Eclipse Temurin Java 21.0.11이고 packaged JAR의 `spring-boot-devtools` entry는 0건이었다. PostGIS host publish port는 0개이고 일반 `up`의 place-sync container도 0개였다.
- 검증 project의 container·network·volume과 새 검증 image를 제거했다. `restplace-dev_postgis-data`는 검증 전후 1개로 유지했다.
- `git diff --check`, 신규 파일 trailing whitespace, 비밀값 패턴, backend 외 변경, Nginx·CI/CD·IaC 산출물 검사를 통과했다.
- 실제 AWS 콘솔, 보안 그룹, EC2 SSH·Docker 설치·배포와 외부 API 호출은 수행하지 않았으며 사용자가 배포 문서에 따라 직접 수행해야 한다.

## GPS 기준 시각 서버 전환

### 문제

- 엣지 장치 Jetson Orin에 RTC 배터리가 없어 부팅 후 NTP 동기화 전까지 절대 시각이 틀어진다.
- 기존 `GpsLocationService`는 장치가 보낸 `recordedAt`을 검증 기준과 계산 기준으로 함께 사용했다. 미래 시각이거나 `app.gps.max-age`(15초)보다 오래된 시각은 400으로 거부했다.
- 결과적으로 장치 시계가 틀어진 동안 모든 좌표가 거부되고 버퍼도 즉시 만료되어 주행 상태와 추천 API 전체가 사용 불가가 된다.

### 변경 파일

- 수정: `gps/dto/request/GpsLocationRequest.java` — `recordedAt`을 선택값 `deviceRecordedAt`으로 변경하고 `@JsonAlias("recordedAt")`으로 기존 필드명 호환 유지
- 수정: `gps/service/GpsLocationService.java` — 서버 `Clock`으로 기준 시각 부여, 시각 검증 제거, 장치 시각 오차 계산과 경고 로그 추가
- 수정: `gps/dto/response/GpsLocationResponse.java` — `receivedAt`, `deviceClockSkewSeconds` 추가
- 수정: `gps/controller/GpsLocationController.java` — 수신 결과 record 전달
- 수정: `common/exception/GlobalExceptionHandler.java` — `INVALID_RECORDED_AT` 핸들러 제거
- 생성: `gps/service/GpsLocationAcceptance.java`
- 삭제: `gps/exception/InvalidGpsRecordedAtException.java`
- 수정: `GpsLocationServiceTest`, `GpsLocationControllerTest`
- 수정: `README.md`, `DECISIONS.md` ADR-019, 이 LOG

### 정책

- 좌표의 기준 시각은 서버 수신 시각이다. 버퍼 만료와 Phase 3 속도·bearing 계산 모두 이 값을 사용한다.
- 장치 시각은 저장하지 않고 `deviceClockSkewSeconds`(장치 - 서버) 진단 값으로만 노출한다. 절댓값 5초 초과 시 서버 로그에 경고를 남긴다.
- 시각을 이유로 좌표를 거부하지 않는다. 좌표 범위 검증과 JSON 파싱 검증은 유지한다.
- 좌표 범위·정확도 검증, 버퍼 크기·보관 시간 설정, 주행 상태 임계값은 변경하지 않았다.

### 검증

- 이 작업 환경에는 JDK와 Maven local repository가 없어 `./mvnw test`를 실행하지 못했다. 전체 회귀는 기존 검증 환경(JDK 25 호스트, Java 21 Temurin)에서 사용자가 실행해야 한다.
- 정적 확인만 수행했다. `InvalidGpsRecordedAtException` 잔여 참조 0건, `service.receive` 호출부 1곳(controller), `GpsLocationResponse.accepted` 호출부 1곳, `new GpsLocationRequest(` 사용은 두 테스트 파일뿐임을 확인했다.

### 남은 문제

- 서버 수신 시각은 네트워크 지연 흔들림을 시간 오차로 그대로 받는다. 좌표가 burst로 도착하면 구간 시간이 실제보다 짧아져 최대 속도 이상치 필터가 해당 구간을 버릴 수 있다.
- 실주행 로그로 흔들림 크기를 측정한 뒤, 필요하면 장치 시각의 상대 간격을 서버 시각에 anchor하는 방식을 도입한다. NTP 동기화 시 발생하는 시각 도약 감지가 함께 필요하다.
- `GpsLocationControllerTest.rejectsMalformedRecordedAt`은 Jackson이 보고하는 논리 property 이름을 확정하지 못해 `details` key 이름 대신 상태 코드만 검증한다.

## 추천 결과 사전 계산과 스냅샷 조회

### 문제

- `GET /api/v1/driving/recommendations`가 요청마다 Phase 5 후보 선택과 카카오모빌리티 다중 목적지 Routing을 동기로 수행했다.
- 조회 지연이 외부 API 왕복 시간에 그대로 묶여 실주행 중 응답이 초 단위로 느려졌고, 외부 API가 느려지면 조회도 같이 느려졌다.

### 생성·수정 파일

- 생성: `recommendation/config/RecommendationPrewarmProperties.java`
- 생성: `recommendation/snapshot/RecommendationSnapshotStore.java`
- 생성: `recommendation/snapshot/RecommendationPrewarmScheduler.java`
- 생성: `recommendation/service/DrivingRecommendationQueryService.java`
- 생성: `recommendation/domain/RecommendationView.java`
- 수정: `recommendation/config/RecommendationConfiguration.java` — `@EnableScheduling`과 prewarm 설정 등록
- 수정: `recommendation/controller/DrivingRecommendationController.java` — 조회 경로를 query service로 변경
- 수정: `recommendation/dto/DrivingRecommendationResponse.java` — `RecommendationView` 입력, `cached`·`snapshotAgeMillis`·`stale` 추가
- 수정: `src/main/resources/application.yml` — `app.recommendation.prewarm` 세 항목
- 생성: `RecommendationPrewarmPropertiesTest`, `DrivingRecommendationQueryServiceTest`, `RecommendationPrewarmSchedulerTest`
- 수정: `DrivingRecommendationControllerTest`
- 생성: `scripts/dev/drive-sim.sh`
- 수정: `compose.ec2-draft.yml`, `.env.ec2.example` — prewarm 세 환경변수 전달
- 생성: `docs/EDGE_INTEGRATION.md` — 엣지 연동 규칙과 GPS 전송 주기 권장값
- 수정: `README.md`, `DECISIONS.md` ADR-020, 이 LOG

### 정책

- `interval` `fixedDelay`로 백그라운드가 추천을 계산해 스냅샷 1슬롯에 보관하고, 공개 API는 스냅샷만 읽는다. 스냅샷은 프로세스 메모리에만 있고 재시작하면 비어 있다.
- 스냅샷이 없으면 최초 1회만 조회 경로에서 동기 계산하고 그 결과도 스냅샷에 채운다.
- `snapshot-max-age`를 넘긴 스냅샷은 동기 재계산 없이 `stale=true`로 그대로 반환한다. 조회를 블로킹하지 않는 것이 사전 계산의 목적이다.
- `snapshot-max-age`는 `interval`보다 짧을 수 없고 두 값 모두 양수여야 한다. 위반 시 기동에 실패한다.
- 사전 계산 실패 시 직전 스냅샷을 보존한다. `RoutingUnavailableException`은 경고 한 줄, 그 외 `RuntimeException`은 스택 트레이스와 함께 경고로 남기며 스케줄러는 예외를 던지지 않는다.
- `enabled=false`면 스케줄러 bean을 등록하지 않고 기존 동기 계산 경로를 사용한다.
- Phase 3 GPS 버퍼, Phase 5 후보 축소, Phase 6 Routing 호출과 점수·정렬·이유 규칙은 변경하지 않았다.

### 계약 변화

- 응답에 `cached`, `snapshotAgeMillis`, `stale`이 추가된다. `generatedAt`은 계산 시각이므로 응답 시각과 다를 수 있다.
- 스냅샷이 한 번 채워진 뒤에는 Routing 장애가 503 `ROUTING_UNAVAILABLE`이 아니라 직전 결과의 `stale=true`로 나타난다. 503은 스냅샷이 빈 상태의 최초 동기 계산 실패에서만 발생한다.

### 회귀 테스트

- 설정: 기본값 바인딩, 유효 override 바인딩, 비양수 duration 거부, `snapshotMaxAge < interval` 거부.
- 조회: 신선한 스냅샷을 재계산 없이 반환, 스냅샷 부재 시 1회만 계산하고 저장, stale 스냅샷도 블로킹 없이 반환, 정확히 상한과 같은 age는 stale 아님, `enabled=false`면 매 요청 계산하고 스냅샷 무시.
- 스케줄러: 계산 결과 저장, Routing 장애 시 직전 스냅샷 보존, 예상 못한 실패 시 직전 스냅샷 보존, 최초 계산 실패 시 스냅샷 빈 상태 유지.
- 컨트롤러: 사전 계산 결과의 신선도 필드 노출, stale 스냅샷 표시. 기존 READY·빈 결과·503·404 테스트는 그대로 유지한다.

### 개발용 주행 시뮬레이터

- `scripts/dev/drive-sim.sh`는 좌표를 실시간 간격으로 연속 전송한 뒤 주행 상태와 추천을 조회하는 스모크 스크립트다. Termux와 일반 리눅스에서 함께 쓴다.
- 폰 시계가 틀어져도 동작하도록 시각 기준을 서버 응답 `Date` 헤더에서 얻는다. `recordedAt`을 무시하는 현재 서버(ADR-019)에서도 그대로 동작한다.
- 시작 좌표는 실제 도로 위여야 한다. 도로에서 먼 좌표는 주행 상태가 READY가 되어도 Routing이 출발지를 도로에 스냅하지 못해 전부 실패한다.

### 검증

- 이 작업 환경에는 JDK와 Maven local repository가 없어 `./mvnw test`를 실행하지 못했다. 전체 회귀는 기존 검증 환경에서 사용자가 실행해야 한다.
- 정적 확인만 수행했다. `DrivingRecommendationService.recommend()`를 호출하는 클래스는 query service와 scheduler 둘뿐이고 controller에는 남지 않았다. `DrivingRecommendationResponse.from`은 `RecommendationView`만 받으며 호출부는 controller 1곳이다. `git diff --check`와 신규 파일 trailing whitespace 검사를 통과했다.

### 남은 문제

- 응답은 최대 `interval`만큼 과거의 계산 결과이며 그 사이 이동 거리만큼 기준 위치가 어긋난다. 90km/h에서 2초는 약 50m다. (주기 기본값은 이후 30초로 변경 — 아래 항목 참고)
- 스냅샷 슬롯이 하나여서 단일 주행 세션만 가정한다. 사용자·차량별 분리는 미결정이다.
- 위치 변화량 기반 조건부 재계산과 사전 계산 주기의 실주행 튜닝은 하지 않았다. 주행하지 않는 동안에는 `NO_LOCATION`으로 외부 호출이 발생하지 않는 것만 확인했다.

## 사전 계산 주기 완화와 Routing 실패 backoff

### 문제

- 사전 계산은 조회 여부와 무관하게 GPS 버퍼에 위치가 있는 동안 계속 돈다. 기본 2초 주기는 카카오 Routing을 시간당 약 1,800회 호출한다.
- 조회 지연을 없애려고 만든 기능이 외부 API 사용량을 시간에 비례해 태우고 있었다. 엣지가 주차 상태로 좌표를 계속 보내면 그대로 누적된다.
- 호출량 제한(429)을 받아도 2초 뒤 똑같이 재시도했다. 어댑터는 `RATE_LIMITED`로 분류하는데 스케줄러가 그 정보를 버리고 경고만 남겼다. 제한 상황을 스스로 악화시키는 구조였다.

### 생성·수정 파일

- 생성: `recommendation/exception/RoutingFailureType.java`
- 수정: `recommendation/exception/RoutingUnavailableException.java` — 실패 유형 보유
- 수정: `recommendation/service/DrivingRecommendationService.java` — 카카오 오류를 Provider 중립 유형으로 변환
- 수정: `recommendation/config/RecommendationPrewarmProperties.java` — 기본값 30s/35s, backoff 두 항목 추가
- 수정: `recommendation/snapshot/RecommendationPrewarmScheduler.java` — `Clock` 주입, 억제 로직
- 수정: `recommendation/service/DrivingRecommendationQueryService.java` — `NO_LOCATION`·방향 없는 스냅샷은 동기 재계산, `DrivingStateService`·`DirectionPolicy` 주입
- 수정: `src/main/resources/application.yml`, `compose.ec2-draft.yml`, `.env.ec2.example`
- 수정: `RecommendationPrewarmSchedulerTest`, `RecommendationPrewarmPropertiesTest`, `DrivingRecommendationQueryServiceTest`, `DrivingRecommendationServiceTest`, `DrivingRecommendationControllerTest`
- 수정: `README.md`, `docs/EDGE_INTEGRATION.md`, `DECISIONS.md` ADR-021, 이 LOG

### 정책

- 기본 주기를 2초 → **30초**, 신선도 상한을 10초 → **35초**로 바꿨다. 시간당 호출이 약 1,800회에서 약 120회로 줄어든다.
- 30초 스냅샷의 위치 오차는 90km/h에서 약 750m, ETA 오차는 약 30초다. 수 km 거리 휴게소의 순위를 뒤집지 않으므로 수용한다.
- `NO_LOCATION` 스냅샷은 캐시하지 않는다. 조회 시 스냅샷이 없는 것과 같이 취급해 동기 계산하고 결과를 채운다. 주기가 길어지면서 생긴 "주행 시작 후 최대 30초 동안 위치 없음 반환" 문제를 막는다. 버퍼가 비어 있으면 이 계산도 외부 호출이 0이다.
- 방향 없이 계산된 스냅샷도 캐시하지 않는다. 스냅샷의 `directionContextAvailable`이 거짓이고 지금은 방향을 쓸 수 있으면 동기 재계산한다. 판단은 GPS 버퍼만 읽으므로 외부 호출이 없고, 추가 호출은 주행 시작 시 최대 1회다. 이 예외가 없으면 방향 무시 결과가 최대 30초 동안 나간다.
- `RATE_LIMITED`는 기본 5분, `AUTHENTICATION_FAILED`(`MISSING_API_KEY` 포함)는 기본 30분 억제한다. 성공하면 즉시 해제한다.
- `TEMPORARY`(timeout, 원격 서버 오류, 응답 형식 오류, 잘못된 요청)는 억제하지 않고 다음 주기에 재시도한다.
- backoff는 주기보다 짧을 수 없다. 짧으면 한 주기도 건너뛰지 못한다.
- 공개 API 계약은 그대로다. 세 유형 모두 503 `ROUTING_UNAVAILABLE`이고, 억제 중에는 직전 스냅샷이 `stale`로 나간다.

### 회귀 테스트

- 스케줄러: `TEMPORARY`는 다음 틱에 재시도, `RATE_LIMITED`는 backoff 동안 호출 0회, backoff 경과 후 재개, 인증 실패는 더 긴 억제, 성공 시 억제 해제, 억제 중 직전 스냅샷 보존, 억제 중 빈 스냅샷도 호출하지 않음, 실패 전에는 억제하지 않음. 시각 이동을 위해 테스트 전용 `MutableClock`을 썼다.
- 설정: 새 기본값 30s/35s/5m/30m 바인딩, override 바인딩, 비양수 backoff 거부, 주기보다 짧은 backoff 거부.
- 서비스: 카카오 7개 오류 유형 → 3개 Provider 중립 유형 매핑을 `@ParameterizedTest`로 검증하고, 메시지에 Provider 상세가 새지 않는 기존 검증을 유지했다.
- 조회: `NO_LOCATION` 스냅샷이면 동기 재계산하고 결과를 저장하는지, 방향 없는 스냅샷 + 지금 방향 사용 가능이면 재계산하는지, 방향이 반영된 스냅샷과 여전히 방향을 못 쓰는 상황에서는 재계산하지 않는지 검증. 기존 5건은 유지했다.

### 검증

- 이 작업 환경에는 JDK와 Maven local repository가 없어 `./mvnw test`를 실행하지 못했다. 전체 회귀는 사용자가 실행해야 한다.
- 정적 확인만 수행했다. `new RoutingUnavailableException()` 무인자 호출 잔여 0건, `RecommendationPrewarmProperties` 생성자 호출부 2곳 모두 5인자로 갱신, `application.yml`·compose·`.env.ec2.example`의 prewarm 기본값 5개 항목이 코드 상수와 일치함을 확인했다.

### 남은 문제

- 위치 변화량 기반 조건부 재계산이 없다. 신호 대기·정체·주차에서도 30초마다 계산한다. 이걸 넣으면 정차 중 호출이 0에 가까워진다.
- 졸음 감지 트리거로 주기를 전환하는 방식은 채택하지 않기로 했다(ADR-021 후단). 엣지는 졸음 상태를 이 백엔드에 전달하지 않는다.
- 호출량 카운터나 쿼터 관측이 없다. 지금은 로그로만 확인한다.
- 카카오 무료 쿼터의 실제 한도를 확인하지 않았다. 시간당 120회가 한도 안인지 개발자 콘솔에서 확인해야 한다.

## EC2 배포와 실측 검증

### 실행 내용

- 이 작업 호스트가 배포 대상 EC2(`i-035e5e7fdac59cc8a`, 공인 IP 13.124.158.105)임을 확인했다. compose project `restplace-ec2`의 working_dir가 이 저장소의 `backend`이므로 배포 소스가 작업 트리 자체이고, 배포에 push가 필요하지 않다.
- 컨테이너 Temurin 21에서 테스트를 실행했다. 호스트에 JDK가 없어도 Docker로 실행할 수 있다.
  - `mvnw test -Dtest='!*PostgisIntegrationTest'`: 314건 통과
  - `mvnw test -Dtest='*PostgisIntegrationTest'`: docker.sock 마운트와 `--network host`로 18건 통과
- `scripts/ec2/deploy.sh`로 배포했다. app 컨테이너만 recreate했고 PostGIS는 유지했다. Flyway가 기존 schema v3을 검증만 하고 migration 없이 통과해 장소 데이터가 보존됐다. 기동 6.5초.

### 실측 확인

- ADR-019: `recordedAt`을 2020년으로 보낸 요청과 시각을 생략한 요청이 모두 200이고 `deviceClockSkewSeconds`가 각각 약 -208015975초와 `null`이었다. 이전 빌드에서는 둘 다 400이었다.
- ADR-020: 응답에 `cached`, `snapshotAgeMillis`, `stale`이 노출된다.
- ADR-021: 한 번 계산한 스냅샷을 22.9초까지 `cached=true`로 재사용하고 다음 주기에 갱신했다. GPS 전송을 멈춘 뒤 15초에 `NO_LOCATION`으로 떨어지고 그 상태에서는 외부 호출이 없었다.
- 전 파이프라인: 검색 8건 → 후보 8건 → routing 1건 요청·1건 성공 → 서울만남(부산)휴게소, 직선 4.29km, 도로 5.49km, ETA 9분, `FORWARD`, 이유 3개. 카카오 키 동작을 확인했다.
- 방향 미반영 구간: 유효 좌표 1개만 있을 때 주행 상태는 `COLLECTING`(`INSUFFICIENT_POINTS`)인데 추천은 `status=READY`, `directionApplied=false`, `directionBand=UNKNOWN`으로 나왔다. 엣지 문서 §3-4의 서술과 일치한다.
- 정확도 필터: 60m 좌표 1건만 보내면 `observed=1`, `valid=0`, `ALL_POINTS_LOW_ACCURACY`였다. 저정확도 좌표가 버퍼 슬롯을 차지한다는 서술을 확인했다.
- 몰아 보내기: 좌표 6개를 간격 없이 전송하면 `observationSeconds=0.057`, `candidateSegments=5`, `used=0`, `ignored=5`, `INSUFFICIENT_OBSERVATION_TIME`이었다. 이 실측값을 엣지 문서 §3-2와 §9에 반영했다.

### 남은 문제

- 테스트 실행이 `target/`과 m2 volume을 root 소유로 남긴다. `target/`은 ignored이므로 저장소에는 영향이 없다.
- 보안 그룹이 IP를 제한하므로 엣지 장치의 공인 IP를 허용 목록에 추가해야 실주행 검증을 할 수 있다. 이동 통신이면 IP가 바뀐다.
