# 운전자 위치 기반 휴식 장소 추천 백엔드 MVP 구현 가이드

> 문서 목적  
> 이 문서는 개발자, Codex, Claude Code 등 구현 주체가 달라져도 동일한 목표와 순서로 작업할 수 있도록 만든 **MVP 구현 명세서이자 작업 가이드라인**이다.  
> 각 단계는 선행 단계의 완료 조건을 만족한 뒤 진행하며, 한 번에 여러 단계를 섞어 구현하지 않는다.

## 0. 현재 우선순위: Fast-Track 기능 MVP

이 섹션은 최초 EC2 기능 초안이 완성될 때까지 아래의 기존 CI/CD·운영 자동화 요구보다 우선한다. 현재 목표는 완성도를 끝없이 높이는 것이 아니라 핵심 기능을 연결해 EC2에서 검증 가능한 초안을 빠르게 만드는 것이다.

### 0.1 현재 목표

```text
GPS 수신
→ 주행 상태 계산
→ PostGIS 실제 휴게소 검색
→ 방향·거리 후보 축소
→ 단일 Routing API로 ETA 계산
→ 추천 API 응답
→ EC2에서 수동 실행
```

### 0.2 최초 초안 지원 범위

- 장소 유형은 `REST_AREA`만 필수로 검증한다.
- 외부 장소 데이터는 현재 한국도로공사 OpenOASIS 휴게소 데이터를 사용한다.
- Routing Provider는 한 개만 구현한다.
- 추천 결과는 최대 3개다.
- 배포는 EC2 수동 배포로 수행한다.
- 실행 구성은 Spring Boot와 PostgreSQL/PostGIS다.

`DROWSINESS_SHELTER`, `PARKING`, `CAFE`, `CONVENIENCE_STORE`, `GAS_STATION`의 실제 데이터 수집과 추천 검증은 첫 EC2 초안 이후로 미룬다. 기존 Java enum과 DB 기준 데이터는 삭제하지 않는다.

### 0.3 최초 EC2 초안까지 연기할 항목

- GitHub Actions, GHCR, 자동 배포와 자동 롤백
- Nginx, HTTPS 인증서 자동화
- 다중 EC2, RDS, 운영 모니터링
- 다중 Routing Provider
- 외부 장소 정기 Scheduler와 동시 sync lock
- `last_seen` 및 삭제·비활성화 정책
- 관리자 장소 CRUD
- 실주행 기반 가중치 보정

### 0.4 유지해야 하는 최소 품질

- 전체 프로젝트 빌드 성공과 핵심 기존 테스트 통과
- GPS 계산과 PostGIS 검색 정확성
- API 키와 DB 비밀번호 미커밋
- 외부 API timeout
- 입력값 검증
- DB 포트 외부 비공개
- Actuator health 확인

### 0.5 간소화된 검증 원칙

각 Phase에서는 관련 단위 테스트, 관련 통합 테스트, 전체 `mvnw test` 1회, `git diff --check`, 비밀값 검사만 수행한다.

다음 검증은 매 Phase마다 반복하지 않는다.

- Windows JDK와 컨테이너 Java 21 이중 전체 테스트
- Docker Compose 전체 기동
- 실데이터 전체 재검증
- named volume 영속성 재검증
- 모든 사소한 기술 부채 수정
- 긴 수십 항목 결과 보고

Java 21 전체 검증, Docker 기동, 실데이터 검증은 Phase 7 전체 기능 연결 완료 후와 EC2 배포 직전에 수행한다.

### 0.6 리뷰 처리 정책

`BLOCKER`는 빌드 실패, 핵심 기능 오동작, 데이터 손상, 비밀값 노출, API 계약 오류, 명백한 계산 오류, EC2 실행 불가다. `BLOCKER`만 현재 Phase에서 수정한다.

`DEFERRED`는 사용되지 않는 모델, 미래 다중 Provider 확장, 추가 수동 검증 harness, 사소한 이름 개선, 완벽한 테스트 커버리지, 운영 최적화, CI/CD, 관측성 고도화다. `DEFERRED`는 LOG 또는 ADR에 한 줄 기록하고 다음 Phase로 넘어간다.

### 0.7 Fast-Track Phase 순서

```text
Phase 5:
현재 후보 축소 완료

Phase 6-Fast:
단일 Routing API 연동
- Routing Provider 한 개
- 상위 후보 3~5개만 호출
- 도로 거리와 ETA
- timeout과 기본 오류 처리
- 복잡한 재시도·병렬화·다중 Adapter 제외

Phase 7-Fast:
추천 API 완성
- GPS 상태
- 후보 검색
- 후보 축소
- Routing
- 상위 3개 응답
- 단순한 추천 이유
- 전체 curl 시나리오 검증

Phase 8-Fast:
EC2 초안 수동 배포
- app + postgis
- 소스 또는 Dockerfile을 EC2에서 직접 빌드
- 수동 docker compose up -d --build
- Actuator 확인
- 추천 API 확인
```

기존 Phase 8~10은 삭제하지 않으며 최초 EC2 기능 초안 이후 진행하는 Post-MVP 운영 단계로 취급한다.

---

## 1. 프로젝트 개요

### 1.1 프로젝트 목표

운전자 단말로부터 일정 간격의 GPS 좌표를 수신하고, 서버에서 최근 GPS 좌표열을 분석하여 다음 정보를 추정한다.

- 현재 이동 속도
- 현재 이동 방위각
- 이동 중인지 정차 중인지
- GPS 데이터의 신뢰 가능 여부

이후 현재 위치와 이동 방향을 기반으로 주변의 휴식 장소 후보를 검색하고, 외부 자동차 길찾기 API를 사용하여 실제 도로 이동거리와 예상 이동시간을 계산한다.

최종적으로 운전자에게 다음과 같은 장소를 우선순위와 추천 근거와 함께 반환한다.

- 졸음쉼터
- 고속도로 휴게소
- 공영주차장
- 주유소
- 향후 확장: 주차 가능한 카페, 편의점, 드라이브스루 매장

### 1.2 핵심 사용자 흐름

```text
운전자 단말
    │
    │ 1초 또는 수초 간격 GPS 전송
    ▼
Spring Boot API
    │
    ├─ GPS 유효성 검증
    ├─ 사용자별 최근 좌표열 저장
    ├─ 속도 및 이동 방향 추정
    ├─ PostGIS에서 주변 휴식 장소 후보 검색
    ├─ 이동 방향과 거리로 1차 후보 축소
    ├─ 외부 길찾기 API로 실제 접근 경로와 ETA 계산
    └─ 점수 기반 추천 결과 응답
```

### 1.3 MVP의 핵심 원칙

1. **익숙한 기술을 유지한다.**
   - Maven
   - Spring MVC
   - MyBatis
   - STS, IntelliJ, VS Code 중 자유롭게 사용

2. **개발 환경과 배포 환경 모두 Docker를 기본 실행 환경으로 사용한다.**

3. **단일 EC2 서버 안에서 Docker Compose로 운영한다.**

4. **마이크로서비스로 분리하지 않는다.**
   - 하나의 Spring Boot 애플리케이션으로 구현한다.
   - 내부 패키지만 책임별로 분리하는 모듈형 모놀리스 구조를 사용한다.

5. **지도 사업자에 종속되지 않도록 외부 API를 인터페이스 뒤에 숨긴다.**

6. **MVP에서는 Map Matching 엔진을 직접 구현하지 않는다.**
   - 최근 GPS 좌표열로 속도와 방위각을 계산한다.
   - 방향 기반 필터는 후보 축소용 휴리스틱으로 사용한다.
   - 실제 접근 가능성과 ETA는 자동차 길찾기 API로 검증한다.
   - 향후 외부 Map Matching API 또는 OSRM/Valhalla 도입이 가능하도록 구조를 열어 둔다.

---

## 2. MVP 범위

### 2.1 반드시 구현할 기능

- GPS 좌표 수신 REST API
- 사용자 또는 운행 세션별 최근 GPS 좌표 보관
- GPS 데이터 유효성 검사
- GPS 이상값 제거
- 두 좌표 사이 거리 계산
- 최근 좌표열 기반 속도 추정
- 최근 좌표열 기반 진행 방향 추정
- PostgreSQL + PostGIS 기반 휴식 장소 저장
- 현재 위치 반경 기반 장소 검색
- 거리와 이동 방향을 이용한 1차 후보 축소
- 외부 길찾기 API 기반 실제 이동거리와 ETA 조회
- 추천 점수 계산
- 추천 장소 목록 응답
- Docker 기반 로컬 개발
- Docker Compose 기반 EC2 배포
- GitHub Actions 기반 CI
- 컨테이너 이미지 저장소 Push
- EC2 수동 또는 반자동 배포
- 애플리케이션 상태 확인 API
- 기본 로그와 예외 처리

### 2.2 MVP에서 우선 지원할 장소

1. 졸음쉼터
2. 고속도로 휴게소
3. 공영주차장
4. 주유소

카페, 편의점, 드라이브스루는 기본 파이프라인이 완성된 후 확장한다.

### 2.3 MVP에서 제외할 기능

- 회원가입 및 로그인
- 결제
- Kubernetes
- ECS
- RDS
- Redis
- Kafka
- Spring WebFlux
- JPA
- 자체 도로 그래프 생성
- 자체 Map Matching 엔진
- 실시간 교통 관제 시스템
- 다중 EC2 자동 확장
- 고가용성 DB 구성
- 모든 장소의 수면 가능 여부 보장
- AI 기반 추천 모델

---

## 3. 기술 스택

| 영역 | 기술 |
|---|---|
| 언어 | Java 21 |
| 프레임워크 | Spring Boot |
| HTTP 처리 | Spring MVC |
| API 형식 | REST API + JSON |
| 빌드 | Maven + Maven Wrapper |
| DB 접근 | MyBatis |
| 데이터베이스 | PostgreSQL + PostGIS |
| 임시 GPS 저장 | Caffeine Cache 또는 ConcurrentHashMap 기반 제한 버퍼 |
| 외부 API 호출 | Spring RestClient 또는 WebClient |
| DB 마이그레이션 | Flyway |
| API 문서 | springdoc-openapi |
| 상태 확인 | Spring Boot Actuator |
| 테스트 | JUnit 5, Mockito, Testcontainers, WireMock |
| 컨테이너 | Docker |
| 로컬/운영 구성 | Docker Compose |
| Reverse Proxy | Nginx |
| 형상 관리 | GitHub |
| CI/CD | GitHub Actions |
| 이미지 저장소 | GitHub Container Registry |
| 서버 | AWS EC2 |

### 3.1 기술 선택 이유

#### Maven

- 팀이 이미 사용 경험을 보유한다.
- Maven Wrapper로 로컬과 CI 환경의 Maven 버전을 통일할 수 있다.
- Spring Boot 빌드, 테스트, 패키징, Docker 이미지 생성에 충분하다.

#### Spring MVC

- REST API는 API 설계 방식이고, Spring MVC는 이를 구현하는 HTTP 프레임워크이다.
- MyBatis와 JDBC가 blocking 방식이므로 Spring WebFlux보다 Spring MVC가 구조적으로 자연스럽다.
- 단일 EC2 기반 MVP의 예상 트래픽에는 충분하다.

#### MyBatis

- PostGIS 전용 SQL 함수를 명확하게 사용할 수 있다.
- 반경 검색, 거리순 정렬, 공간 인덱스 사용 등 복잡한 공간 쿼리를 직접 제어하기 쉽다.
- 팀의 기존 경험을 재사용할 수 있다.

#### PostgreSQL + PostGIS

- 위치 반경 검색과 거리 계산을 DB에서 효율적으로 수행할 수 있다.
- 공간 인덱스인 GiST를 사용할 수 있다.
- 향후 도로, 경로, 영역 기반 기능으로 확장하기 좋다.

---

## 4. 전체 아키텍처

### 4.1 논리 아키텍처

```text
┌───────────────────────────────┐
│ 운전자 단말                    │
│ GPS 좌표 + 측정 시각 전송       │
└───────────────┬───────────────┘
                │ HTTPS
                ▼
┌───────────────────────────────┐
│ Nginx                         │
│ TLS, Reverse Proxy            │
└───────────────┬───────────────┘
                ▼
┌───────────────────────────────────────────────────┐
│ Spring Boot                                       │
│                                                   │
│ GPS API                                           │
│   └─ GPS 상태 추정                                │
│                                                   │
│ Recommendation API                                │
│   ├─ 주변 장소 검색                              │
│   ├─ 방향 기반 후보 축소                         │
│   ├─ Routing API 호출                            │
│   └─ 추천 점수 계산                              │
│                                                   │
│ External API Adapter                              │
│   ├─ Place Search Adapter                         │
│   └─ Route Calculation Adapter                    │
└──────────────┬────────────────────────────────────┘
               │
               ▼
┌───────────────────────────────┐
│ PostgreSQL + PostGIS          │
│ 휴식 장소, 출처, 시설 정보     │
└───────────────────────────────┘
```

### 4.2 EC2 배포 구조

```text
AWS EC2
└── Docker Compose
    ├── nginx
    ├── app
    └── postgis
        └── Docker Volume 또는 EBS 영속 저장
```

### 4.3 네트워크 원칙

- 외부에 공개하는 포트
  - 80: HTTP
  - 443: HTTPS
  - 22: 관리용 SSH, 가능한 접근 IP 제한

- 외부에 공개하지 않는 포트
  - 8080: Spring Boot
  - 5432: PostgreSQL

- Nginx만 외부 요청을 받고 Spring Boot로 전달한다.
- Spring Boot와 PostgreSQL은 Docker 내부 네트워크에서만 통신한다.

---

## 5. 권장 저장소 구조

```text
rest-place-recommendation/
├── .github/
│   └── workflows/
│       ├── ci.yml
│       └── deploy.yml
├── docker/
│   └── nginx/
│       └── nginx.conf
├── docs/
│   ├── API.md
│   ├── ARCHITECTURE.md
│   └── DECISIONS.md
├── src/
│   ├── main/
│   │   ├── java/com/example/restplace/
│   │   │   ├── RestPlaceApplication.java
│   │   │   ├── common/
│   │   │   │   ├── config/
│   │   │   │   ├── exception/
│   │   │   │   └── response/
│   │   │   ├── gps/
│   │   │   │   ├── controller/
│   │   │   │   ├── service/
│   │   │   │   ├── domain/
│   │   │   │   └── cache/
│   │   │   ├── place/
│   │   │   │   ├── controller/
│   │   │   │   ├── service/
│   │   │   │   ├── domain/
│   │   │   │   ├── repository/
│   │   │   │   └── mapper/
│   │   │   ├── recommendation/
│   │   │   │   ├── controller/
│   │   │   │   ├── service/
│   │   │   │   ├── domain/
│   │   │   │   └── policy/
│   │   │   └── routing/
│   │   │       ├── port/
│   │   │       └── adapter/
│   │   └── resources/
│   │       ├── application.yml
│   │       ├── application-local.yml
│   │       ├── application-prod.yml
│   │       ├── mapper/
│   │       └── db/migration/
│   └── test/
├── .dockerignore
├── .gitignore
├── Dockerfile
├── Dockerfile.dev
├── compose.dev.yml
├── compose.prod.yml
├── pom.xml
├── mvnw
├── mvnw.cmd
└── README.md
```

### 5.1 패키지 책임

#### `gps`

GPS 좌표 수신, 좌표열 관리, 속도·방향 계산을 담당한다.

#### `place`

휴식 장소 데이터의 저장과 검색을 담당한다.

#### `routing`

외부 자동차 길찾기 API 연동을 담당한다.

#### `recommendation`

GPS 상태, 장소 후보, 길찾기 결과를 조합하여 최종 추천 순서를 결정한다.

#### `common`

전역 예외 처리, 응답 형식, 공통 설정을 담당한다.

---

## 6. 도메인 모델

### 6.1 GPS 포인트

```java
public record GpsPoint(
    double latitude,
    double longitude,
    Instant measuredAt,
    Instant receivedAt
) {
}
```

### 6.2 운행 상태

```java
public record DrivingState(
    double latitude,
    double longitude,
    double speedKph,
    double headingDegrees,
    boolean moving,
    double confidence
) {
}
```

### 6.3 휴식 장소 유형

```java
public enum RestPlaceType {
    DROWSY_SHELTER,
    HIGHWAY_REST_AREA,
    PUBLIC_PARKING,
    GAS_STATION,
    CAFE,
    CONVENIENCE_STORE
}
```

### 6.4 휴식 장소

```java
public class RestPlace {
    private Long id;
    private String name;
    private RestPlaceType type;
    private double latitude;
    private double longitude;
    private String roadName;
    private String direction;
    private Boolean toiletAvailable;
    private Integer parkingCapacity;
    private String source;
    private String sourcePlaceId;
    private Instant dataUpdatedAt;
}
```

### 6.5 경로 추정 결과

```java
public record RouteEstimate(
    Long placeId,
    long distanceMeters,
    long durationSeconds,
    long detourSeconds,
    boolean reachable
) {
}
```

### 6.6 추천 결과

```java
public record RestPlaceRecommendation(
    Long placeId,
    String name,
    RestPlaceType type,
    double latitude,
    double longitude,
    long distanceMeters,
    long etaSeconds,
    double score,
    String confidence,
    List<String> reasons
) {
}
```

---

## 7. API 명세

## 7.1 GPS 좌표 전송

```http
POST /api/v1/driving-sessions/{sessionId}/gps-points
Content-Type: application/json
```

### 요청

```json
{
  "latitude": 37.5012,
  "longitude": 127.0396,
  "measuredAt": "2026-07-29T17:00:02+09:00"
}
```

### 응답

초기 좌표가 부족한 경우:

```json
{
  "sessionId": "session-123",
  "state": "COLLECTING",
  "collectedPointCount": 3,
  "requiredPointCount": 5
}
```

속도와 방향을 계산할 수 있는 경우:

```json
{
  "sessionId": "session-123",
  "state": "READY",
  "drivingState": {
    "latitude": 37.5012,
    "longitude": 127.0396,
    "speedKph": 62.4,
    "headingDegrees": 91.2,
    "moving": true,
    "confidence": 0.88
  }
}
```

### 검증 규칙

- 위도: -90 이상 90 이하
- 경도: -180 이상 180 이하
- 측정 시각은 미래 시간이 아니어야 한다.
- 측정 시각이 현재보다 지나치게 오래되었다면 거부한다.
- 같은 세션에서 이전 좌표보다 오래된 좌표는 무시하거나 오류 처리한다.
- 물리적으로 불가능한 순간 이동은 이상값으로 간주한다.

---

## 7.2 휴식 장소 추천

```http
GET /api/v1/driving-sessions/{sessionId}/recommendations
```

### Query Parameter

| 이름 | 필수 | 예시 | 설명 |
|---|---:|---|---|
| `radiusMeters` | 아니오 | 20000 | 검색 반경 |
| `maxEtaMinutes` | 아니오 | 20 | 최대 ETA |
| `limit` | 아니오 | 5 | 최대 결과 개수 |
| `placeTypes` | 아니오 | DROWSY_SHELTER,HIGHWAY_REST_AREA | 장소 유형 |

### 응답

```json
{
  "sessionId": "session-123",
  "drivingState": {
    "speedKph": 62.4,
    "headingDegrees": 91.2,
    "confidence": 0.88
  },
  "recommendations": [
    {
      "placeId": 1024,
      "name": "○○ 졸음쉼터",
      "placeType": "DROWSY_SHELTER",
      "location": {
        "latitude": 37.5123,
        "longitude": 127.0832
      },
      "route": {
        "distanceMeters": 6200,
        "etaSeconds": 320,
        "detourSeconds": 45
      },
      "score": 91.4,
      "confidence": "HIGH",
      "reasons": [
        "현재 진행 방향 전방에 위치",
        "예상 도착시간 6분 이내",
        "공식 휴게시설"
      ]
    }
  ]
}
```

### 오류 응답 예시

```json
{
  "code": "INSUFFICIENT_GPS_DATA",
  "message": "진행 방향을 계산할 수 있는 GPS 데이터가 부족합니다.",
  "details": {
    "collectedPointCount": 2,
    "requiredPointCount": 5
  }
}
```

---

## 8. GPS 상태 추정 명세

### 8.1 입력 데이터

최소 입력값:

- `sessionId`
- `latitude`
- `longitude`
- `measuredAt`

서버가 추가하는 값:

- `receivedAt`

### 8.2 좌표 보관 정책

- 세션별 최근 좌표를 보관한다.
- 기본 보관 개수: 15개
- 기본 보관 시간: 최근 15초
- 둘 중 하나를 초과하면 오래된 좌표를 제거한다.
- 세션이 일정 시간 동안 갱신되지 않으면 캐시에서 제거한다.
- 추천 초기값:
  - 캐시 만료: 5분
  - 좌표 수집 주기: 1초
  - 최소 유효 좌표 수: 5개
  - 방향 계산 최소 이동거리: 20m

모든 임계값은 설정 파일로 분리한다.

```yaml
gps:
  buffer:
    max-points: 15
    max-age-seconds: 15
  inference:
    min-points: 5
    min-displacement-meters: 20
    max-valid-speed-kph: 200
    session-expire-minutes: 5
```

### 8.3 거리 계산

두 GPS 좌표 사이의 지표면 거리는 Haversine 공식을 사용한다.

구현 시 다음을 검증한다.

- 같은 좌표의 거리는 0에 가까워야 한다.
- 서울과 부산 등 알려진 좌표 쌍을 이용해 오차 범위를 확인한다.
- 계산 결과 단위는 미터로 통일한다.

### 8.4 속도 계산

각 인접 좌표 구간에 대해 다음을 계산한다.

```text
구간 속도 = 구간 거리 / 측정 시각 차이
```

단위 변환:

```text
m/s × 3.6 = km/h
```

여러 구간 속도 중 중앙값을 기본 추정 속도로 사용한다.

이유:

- 평균은 GPS 튐에 민감하다.
- 중앙값은 일부 이상값의 영향을 덜 받는다.

### 8.5 진행 방향 계산

- 최근 좌표열 중 충분한 거리 차이가 있는 두 점을 선택한다.
- 오래된 유효 좌표에서 최신 좌표로 향하는 초기 방위각을 계산한다.
- 결과 범위는 0 이상 360 미만으로 정규화한다.

방위각 정의:

| 각도 | 방향 |
|---:|---|
| 0 | 북 |
| 90 | 동 |
| 180 | 남 |
| 270 | 서 |

### 8.6 이상값 필터

다음 좌표는 이상값 후보로 간주한다.

- 위도·경도 범위 초과
- 시간 역전
- 동일 시각 중복
- 순간 속도가 설정된 최대 속도를 초과
- 매우 짧은 시간에 지나치게 먼 거리 이동
- 동일한 GPS 포인트가 비정상적으로 반복
- 측정 시각이 지나치게 오래됨

이상값은 전체 세션을 실패시키지 않고 해당 포인트만 제외하는 것을 기본 정책으로 한다.

### 8.7 정차 상태

다음 조건을 일정 시간 만족하면 정차 상태로 판단한다.

- 최근 좌표 이동거리가 매우 작음
- 추정 속도가 정차 임계값 미만

정차 중에는 새 방위각을 신뢰하지 않는다.

- 마지막으로 신뢰 가능했던 방위각을 짧은 시간 유지하거나
- 방향 신뢰도를 낮추고 위치 중심 추천만 수행한다.

### 8.8 신뢰도

MVP에서는 다음 요소를 이용해 규칙 기반 신뢰도를 계산한다.

- 유효 좌표 수
- 전체 이동거리
- 구간별 방위각 분산
- 속도 이상값 개수
- 최신 좌표의 시간 신선도

신뢰도는 0.0 이상 1.0 이하로 반환한다.

---

## 9. 후보 장소 검색 명세

### 9.1 기본 검색

PostGIS에서 현재 위치 반경 내 장소를 조회한다.

개념 SQL:

```sql
SELECT
    id,
    name,
    place_type,
    latitude,
    longitude,
    ST_Distance(
        location,
        ST_SetSRID(ST_MakePoint(#{longitude}, #{latitude}), 4326)::geography
    ) AS straight_distance_meters
FROM rest_place
WHERE ST_DWithin(
    location,
    ST_SetSRID(ST_MakePoint(#{longitude}, #{latitude}), 4326)::geography,
    #{radiusMeters}
)
ORDER BY straight_distance_meters ASC
LIMIT #{candidateLimit};
```

### 9.2 공간 인덱스

```sql
CREATE INDEX idx_rest_place_location
ON rest_place
USING GIST (location);
```

공간 인덱스 생성 여부는 반드시 실행 계획으로 검증한다.

### 9.3 방향 기반 후보 축소

현재 위치에서 후보 장소까지의 방위각을 계산한다.

```text
방향 차이 = 현재 진행 방위각과 후보 장소 방위각의 최소 각도 차이
```

예:

- 0도에 가까움: 정면
- 90도에 가까움: 측면
- 180도에 가까움: 후방

방향 정보는 절대 제거 기준보다 점수와 우선순위에 먼저 사용한다.

권장 정책:

- 0°~60°: 높은 가점
- 60°~120°: 중립 또는 낮은 가점
- 120°~180°: 감점

GPS 신뢰도가 낮다면 방향 점수의 가중치를 낮춘다.

### 9.4 후보 수 제한

모든 후보에 길찾기 API를 호출하지 않는다.

권장 흐름:

```text
PostGIS 반경 검색: 최대 100개
→ 거리, 장소 유형, 방향 점수 계산
→ 상위 10~20개 선택
→ 길찾기 API 검증
→ 최종 3~5개 반환
```

---

## 10. 외부 길찾기 API 연동 명세

### 10.1 역할

길찾기 API는 다음을 검증한다.

- 자동차로 실제 접근 가능한가
- 실제 도로 이동거리는 얼마인가
- 예상 이동시간은 얼마인가
- 직선거리와 도로거리가 지나치게 차이 나는가
- 반대편 도로나 우회 경로인지

### 10.2 추상화 인터페이스

```java
public interface RouteCalculationPort {

    List<RouteEstimate> calculate(
        DrivingState origin,
        List<RestPlaceCandidate> destinations
    );
}
```

외부 사업자 구현체:

```text
RouteCalculationPort
├── KakaoRouteAdapter
├── NaverRouteAdapter
└── FakeRouteAdapter
```

비즈니스 서비스는 특정 지도 사업자의 DTO나 응답 형식에 의존하지 않는다.

### 10.3 타임아웃

외부 API 호출은 반드시 타임아웃을 설정한다.

권장 초기값:

- 연결 타임아웃: 2초
- 응답 타임아웃: 3초
- 전체 요청 타임아웃: 5초

### 10.4 실패 정책

- 전체 외부 API가 실패하더라도 서버가 무한 대기하지 않아야 한다.
- 일부 후보 실패 시 성공한 후보만 반환할 수 있다.
- 모든 후보의 경로 계산 실패 시 명확한 오류 또는 직선거리 기반 임시 결과를 반환한다.
- 재시도는 무조건 사용하지 않는다.
- 타임아웃, 429, 일시적 5xx에 한정하여 적은 횟수로만 재시도한다.

### 10.5 API 키

API 키는 코드와 Git 저장소에 포함하지 않는다.

```text
ROUTE_API_KEY
PLACE_API_KEY
```

로컬에서는 `.env` 또는 IDE 환경변수를 사용하고, GitHub Actions에서는 GitHub Secrets를 사용한다.

---

## 11. 추천 점수 정책

### 11.1 원칙

MVP에서는 AI 모델이 아니라 명시적 규칙 기반 점수를 사용한다.

```text
최종 점수
= 장소 유형 점수
+ ETA 점수
+ 방향 점수
+ 시설 점수
+ 데이터 신뢰도 점수
- 우회 페널티
- 불확실성 페널티
```

### 11.2 초기 가중치 예시

| 요소 | 점수 예시 |
|---|---:|
| 졸음쉼터 | +40 |
| 고속도로 휴게소 | +35 |
| 공영주차장 | +20 |
| 주유소 | +15 |
| ETA 5분 이하 | +30 |
| ETA 10분 이하 | +20 |
| ETA 20분 이하 | +10 |
| 진행 방향 전방 | +15 |
| 화장실 있음 | +5 |
| 충분한 주차면 | +5 |
| 큰 우회 | -20 |
| 데이터 신뢰도 낮음 | -10 |

가중치는 코드 상수가 아니라 설정 또는 정책 클래스로 분리한다.

### 11.3 설명 가능한 추천

결과에는 추천 점수만 반환하지 않고 추천 근거를 함께 반환한다.

예:

```json
"reasons": [
  "예상 도착시간 5분",
  "현재 진행 방향 전방",
  "공식 졸음쉼터",
  "화장실 이용 가능"
]
```

---

## 12. 데이터베이스 명세

### 12.1 `rest_place`

```sql
CREATE TABLE rest_place (
    id BIGSERIAL PRIMARY KEY,
    name VARCHAR(200) NOT NULL,
    place_type VARCHAR(50) NOT NULL,
    location GEOGRAPHY(POINT, 4326) NOT NULL,
    latitude DOUBLE PRECISION NOT NULL,
    longitude DOUBLE PRECISION NOT NULL,
    road_name VARCHAR(200),
    route_number VARCHAR(100),
    direction VARCHAR(100),
    toilet_available BOOLEAN,
    parking_capacity INTEGER,
    business_hours VARCHAR(500),
    source VARCHAR(100) NOT NULL,
    source_place_id VARCHAR(200),
    data_updated_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
    CONSTRAINT uk_rest_place_source UNIQUE (source, source_place_id)
);
```

### 12.2 GPS 데이터 저장 여부

MVP에서는 최근 GPS 좌표를 DB에 영구 저장하지 않는다.

이유:

- 속도와 방향 계산에는 최근 수초의 데이터만 필요하다.
- 개인정보 및 위치정보 저장 범위를 줄일 수 있다.
- DB 쓰기 부하를 줄일 수 있다.

디버깅 또는 성능 분석이 필요하다면 별도 동의와 보존 정책을 설계한 뒤 도입한다.

---

## 13. Docker 개발 환경

### 13.1 개발 모드

```text
Docker Compose
├── app-dev
└── postgis-dev
```

실행:

```bash
docker compose -f compose.dev.yml up --build
```

중지:

```bash
docker compose -f compose.dev.yml down
```

데이터까지 삭제:

```bash
docker compose -f compose.dev.yml down -v
```

### 13.2 `Dockerfile.dev` 원칙

- JDK 포함
- Maven Wrapper 사용
- 프로젝트 소스를 볼륨으로 마운트
- Maven 캐시 볼륨 사용
- Spring Boot 개발 실행
- 원격 디버깅 포트를 선택적으로 노출

예시:

```dockerfile
FROM eclipse-temurin:21-jdk

WORKDIR /workspace

COPY .mvn .mvn
COPY mvnw pom.xml ./

RUN chmod +x mvnw
RUN ./mvnw dependency:go-offline

CMD ["./mvnw", "spring-boot:run"]
```

### 13.3 운영용 `Dockerfile`

멀티 스테이지 빌드를 사용한다.

```dockerfile
FROM eclipse-temurin:21-jdk AS builder

WORKDIR /workspace

COPY . .
RUN chmod +x mvnw
RUN ./mvnw clean package -DskipTests

FROM eclipse-temurin:21-jre

WORKDIR /app

COPY --from=builder /workspace/target/*.jar app.jar

ENTRYPOINT ["java", "-jar", "app.jar"]
```

### 13.4 개발과 운영의 차이

| 항목 | 개발 | 운영 |
|---|---|---|
| 소스 마운트 | 사용 | 사용하지 않음 |
| Maven | 컨테이너 내부 사용 | 최종 이미지에 없음 |
| JDK | 사용 | JRE 사용 가능 |
| 코드 변경 반영 | 재컴파일 | 새 이미지 빌드 |
| DB 데이터 | 개발 볼륨 | 운영 영속 볼륨 |
| Debug 포트 | 선택적 공개 | 공개 금지 |

---

## 14. 로컬 환경 설정

### 14.1 환경변수

```text
SPRING_PROFILES_ACTIVE=local
DB_HOST=postgis
DB_PORT=5432
DB_NAME=restplace
DB_USERNAME=restplace
DB_PASSWORD=change-me
ROUTE_API_BASE_URL=...
ROUTE_API_KEY=...
```

### 14.2 금지 사항

- 비밀번호를 `application.yml`에 하드코딩하지 않는다.
- API 키를 Git에 커밋하지 않는다.
- `.env` 파일을 Git에 커밋하지 않는다.
- 운영 DB 포트를 인터넷에 공개하지 않는다.

---

## 15. 테스트 전략

### 15.1 단위 테스트

반드시 테스트할 대상:

- Haversine 거리 계산
- 속도 계산
- 방위각 계산
- 각도 차이 계산
- 중앙값 계산
- 이상값 필터
- 정차 판정
- 추천 점수 계산

### 15.2 서비스 테스트

- GPS 좌표 부족 시 `COLLECTING`
- 충분한 좌표 수집 후 `READY`
- 이상값이 포함되어도 나머지 좌표로 계산
- 정차 상태에서 방향 신뢰도 감소
- 후보가 없을 때 빈 목록 반환
- 일부 Routing 실패 시 성공 후보만 반환
- 모든 Routing 실패 시 정의된 fallback 동작

### 15.3 DB 통합 테스트

Testcontainers의 PostGIS 이미지를 사용한다.

검증 항목:

- 반경 검색
- 거리순 정렬
- 공간 인덱스 사용 가능 여부
- 장소 유형 필터
- 중복 데이터 제약 조건

### 15.4 외부 API 테스트

WireMock 또는 MockWebServer를 사용한다.

검증 항목:

- 정상 응답
- 타임아웃
- 429 응답
- 500 응답
- 일부 목적지 실패
- 잘못된 JSON 응답

### 15.5 Docker 검증

```bash
docker compose -f compose.dev.yml up --build
curl http://localhost:8080/actuator/health
```

운영 이미지 검증:

```bash
docker build -t rest-place-server:test .
docker run --rm rest-place-server:test
```

---

## 16. Git 브랜치와 작업 규칙

### 16.1 권장 브랜치

```text
main
develop
feature/*
fix/*
chore/*
```

팀 규모가 작다면 `main + feature/*`만 사용해도 된다.

### 16.2 한 브랜치의 작업 범위

하나의 브랜치는 하나의 명확한 목적만 가진다.

좋은 예:

```text
feature/gps-point-api
feature/gps-speed-estimation
feature/postgis-nearby-search
feature/route-api-adapter
chore/docker-dev-environment
```

나쁜 예:

```text
feature/backend-all
feature/everything
```

### 16.3 커밋 원칙

- 한 커밋은 하나의 논리적 변경을 담는다.
- 생성 파일 전체와 기능 구현을 한 커밋에 섞지 않는다.
- 테스트가 실패하는 상태를 main에 병합하지 않는다.
- 비밀값을 커밋하지 않는다.

---

## 17. GitHub Actions CI

### 17.1 PR CI

Pull Request마다 다음을 수행한다.

```text
코드 Checkout
→ Java 21 설정
→ Maven Wrapper 테스트
→ Maven 패키징
→ Docker 이미지 빌드
```

성공 조건:

- 모든 테스트 통과
- JAR 생성 성공
- Docker 이미지 빌드 성공

### 17.2 CI 예시 구조

```yaml
name: CI

on:
  pull_request:
  push:
    branches:
      - main

jobs:
  test-and-build:
    runs-on: ubuntu-latest

    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-java@v4
        with:
          distribution: temurin
          java-version: 21
          cache: maven

      - name: Grant execute permission
        run: chmod +x mvnw

      - name: Test
        run: ./mvnw clean test

      - name: Package
        run: ./mvnw package -DskipTests

      - name: Docker build
        run: docker build -t rest-place-server:${{ github.sha }} .
```

---

## 18. 컨테이너 이미지 배포

### 18.1 이미지 태그

다음 두 태그를 함께 사용한다.

```text
ghcr.io/<owner>/rest-place-server:latest
ghcr.io/<owner>/rest-place-server:<commit-sha>
```

`latest`만 사용하지 않는다.

커밋 SHA 태그를 남겨야 이전 버전으로 롤백할 수 있다.

### 18.2 배포 단계

초기 MVP에서는 다음 순서를 권장한다.

#### 1단계

- CI 자동화
- 이미지 Push 자동화
- EC2 배포는 수동

#### 2단계

- GitHub Actions의 `workflow_dispatch`로 수동 배포

#### 3단계

- main 병합 후 자동 배포

---

## 19. EC2 배포 절차

### 19.1 최초 설정

EC2에 설치:

- Docker Engine
- Docker Compose Plugin
- Git 또는 배포용 Compose 파일
- Nginx 인증서 도구 또는 외부 TLS 구성

### 19.2 운영 디렉터리 예시

```text
/opt/rest-place/
├── compose.prod.yml
├── .env
└── nginx/
    └── nginx.conf
```

### 19.3 배포 명령

```bash
cd /opt/rest-place
docker compose -f compose.prod.yml pull
docker compose -f compose.prod.yml up -d
docker compose -f compose.prod.yml ps
```

### 19.4 상태 확인

```bash
curl -f http://localhost/actuator/health
```

실패 시:

```bash
docker compose -f compose.prod.yml logs --tail=200 app
```

### 19.5 롤백

이전 이미지 태그로 `.env` 또는 Compose 변수 변경:

```text
APP_IMAGE_TAG=<previous-commit-sha>
```

이후:

```bash
docker compose -f compose.prod.yml up -d
```

---

## 20. 보안 요구사항

- HTTPS 사용
- API 키와 DB 비밀번호는 환경변수 또는 Secrets 사용
- PostgreSQL 포트 외부 비공개
- Spring Boot 8080 포트 외부 비공개
- SSH 접근 IP 제한
- 요청 본문 크기 제한
- GPS 입력값 검증
- 로그에 API 키와 DB 비밀번호 출력 금지
- 로그에 정밀 GPS 좌표를 불필요하게 장기간 남기지 않음
- 운영 환경에서 Swagger 공개 범위를 검토
- GitHub Actions에서 Secrets를 echo하지 않음

---

## 21. 로그와 모니터링

### 21.1 필수 로그

- 요청 ID
- 세션 ID의 비식별 형태
- GPS 포인트 유효성 검사 결과
- 유효 포인트 수
- 추정 속도와 방향의 신뢰도
- 장소 후보 수
- Routing API 호출 시간
- 최종 반환 후보 수
- 외부 API 오류 유형
- 전체 요청 처리시간

### 21.2 로그 금지 항목

- API 키
- DB 비밀번호
- 전체 Authorization 헤더
- 불필요한 정밀 위치 기록
- 외부 API의 민감한 원문 응답

### 21.3 상태 확인

Spring Boot Actuator:

```text
/actuator/health
```

Docker healthcheck와 연결한다.

---

## 22. 순차 구현 계획

각 Phase는 이전 Phase의 완료 조건을 모두 만족한 뒤 진행한다.

# Phase 0. 프로젝트 골격

### 작업

- Maven Spring Boot 프로젝트 생성
- Java 21 설정
- Spring MVC 추가
- MyBatis 추가
- Validation 추가
- Actuator 추가
- 기본 예외 응답 형식 작성
- Maven Wrapper 포함
- 기본 README 작성

### 완료 조건

- `./mvnw test` 성공
- 애플리케이션 실행 성공
- `/actuator/health`가 `UP` 반환

---

# Phase 1. Docker 개발 환경

### 작업

- `Dockerfile.dev` 작성
- 운영용 `Dockerfile` 작성
- PostGIS 컨테이너 추가
- `compose.dev.yml` 작성
- 환경변수 분리
- Flyway 초기 마이그레이션 추가

### 완료 조건

```bash
docker compose -f compose.dev.yml up --build
```

위 명령만으로 Spring Boot와 PostGIS가 실행된다.

---

# Phase 2. GPS 좌표 수신

### 작업

- GPS 요청 DTO 작성
- Bean Validation 적용
- 세션별 좌표 버퍼 구현
- 좌표 추가 API 구현
- 시간 역전과 중복 처리
- 캐시 만료 정책 구현

### 완료 조건

- 한 세션에 좌표가 순서대로 쌓인다.
- 최대 개수와 최대 시간이 적용된다.
- 오래된 세션이 자동 제거된다.
- 잘못된 위도·경도 요청이 400으로 처리된다.

---

# Phase 3. 속도와 방향 추정

### 작업

- Haversine 거리 함수
- 구간 속도 계산
- 중앙값 속도
- Bearing 계산
- 이상값 제거
- 정차 판정
- 신뢰도 계산

### 완료 조건

- 직선 이동 테스트에서 예상 속도와 방향이 나온다.
- GPS 튐 한 개가 있어도 결과가 크게 흔들리지 않는다.
- 정차 시 `moving=false`가 반환된다.
- 단위 테스트가 작성된다.

---

# Phase 4. 휴식 장소 DB

### 작업

- `rest_place` 테이블 생성
- 공간 인덱스 생성
- 샘플 졸음쉼터 데이터 삽입
- MyBatis Mapper 작성
- 반경 검색 구현
- 거리순 정렬 구현

### 완료 조건

- 현재 좌표 기준 반경 검색이 동작한다.
- 거리가 오름차순으로 반환된다.
- PostGIS 통합 테스트가 통과한다.

---

# Phase 5. 후보 축소

### 작업

- 현재 위치에서 장소까지 방위각 계산
- 현재 진행 방향과의 각도 차이 계산
- 장소 유형 우선순위 적용
- 후보 최대 개수 제한
- 낮은 GPS 신뢰도 시 방향 가중치 축소

### 완료 조건

- 전방 장소가 후방 장소보다 우선된다.
- 방향 정보가 불확실할 때 후방 장소를 무조건 제거하지 않는다.
- 외부 API 호출 전 후보 수가 설정값 이하로 줄어든다.

---

# Phase 6. Routing API

### 작업

- `RouteCalculationPort` 정의
- Fake Adapter 구현
- 실제 지도 사업자 Adapter 구현
- 타임아웃 설정
- 오류 매핑
- 일부 실패 처리

### 완료 조건

- 비즈니스 서비스가 특정 사업자 DTO에 의존하지 않는다.
- 정상, 타임아웃, 429, 500 테스트가 존재한다.
- 실제 도로 거리와 ETA가 추천 결과에 포함된다.

---

# Phase 7. 추천 API

### 작업

- 추천 점수 정책 구현
- 추천 이유 생성
- 결과 정렬
- 최대 반환 개수 적용
- API 문서화

### 완료 조건

- GPS 좌표 수집부터 추천 결과까지 전체 흐름이 동작한다.
- 각 추천 결과에 점수와 이유가 포함된다.
- Routing 실패 정책이 명확히 동작한다.

---

# Phase 8. 운영 Docker Compose

> Fast-Track 상태: 최초 EC2 기능 초안 이후 진행하는 Post-MVP 운영 단계

### 작업

- `compose.prod.yml`
- Nginx 설정
- 내부 네트워크
- DB 영속 볼륨
- Healthcheck
- 운영 환경변수

### 완료 조건

- 로컬에서 운영 구성을 재현할 수 있다.
- 외부에서는 Nginx 포트만 접근 가능하다.
- app과 DB가 health 상태를 가진다.

---

# Phase 9. GitHub Actions CI

> Fast-Track 상태: 최초 EC2 기능 초안 이후 진행하는 Post-MVP 운영 단계

### 작업

- PR 테스트
- Maven 패키징
- Docker 빌드
- 브랜치 보호 규칙

### 완료 조건

- 테스트 실패 시 PR 체크가 실패한다.
- Dockerfile 오류 시 CI가 실패한다.
- main 직접 Push를 제한한다.

---

# Phase 10. GHCR와 EC2 배포

> Fast-Track 상태: 최초 EC2 기능 초안 이후 진행하는 Post-MVP 운영 단계

### 작업

- GHCR 로그인과 Push
- 커밋 SHA 이미지 태그
- EC2 Docker Compose 배포
- 수동 배포 문서화
- 상태 확인
- 롤백 절차 검증

### 완료 조건

- main 이미지가 GHCR에 올라간다.
- EC2가 해당 이미지를 Pull하여 실행한다.
- `/actuator/health`가 외부에서 정상 응답한다.
- 이전 SHA 이미지로 롤백할 수 있다.

---

## 23. 구현 주체를 위한 작업 규칙

Codex, Claude Code 또는 새로운 개발자는 아래 규칙을 따른다.

### 23.1 작업 전

1. 이 문서를 읽는다.
2. 현재 Phase와 완료된 Phase를 확인한다.
3. 기존 코드와 테스트를 먼저 읽는다.
4. 작업 범위를 한 문장으로 정의한다.
5. 수정할 파일 목록을 먼저 제시한다.

### 23.2 작업 중

- 현재 Phase 밖의 기능을 임의로 추가하지 않는다.
- Maven을 Gradle로 변경하지 않는다.
- MyBatis를 JPA로 변경하지 않는다.
- Spring MVC를 WebFlux로 변경하지 않는다.
- Redis, Kafka, Kubernetes 등을 임의로 추가하지 않는다.
- 외부 API DTO를 비즈니스 계층까지 노출하지 않는다.
- 비밀값을 코드에 하드코딩하지 않는다.
- 기존 테스트를 삭제하여 통과시키지 않는다.
- 대규모 리팩터링과 기능 구현을 한 작업에 섞지 않는다.
- 요청되지 않은 파일을 불필요하게 포맷팅하지 않는다.

### 23.3 작업 후

1. 변경 파일 목록을 작성한다.
2. 구현 내용을 요약한다.
3. 실행한 명령을 작성한다.
4. 테스트 결과를 작성한다.
5. 미완료 사항과 위험을 작성한다.
6. 다음으로 진행할 단일 작업을 제안한다.

### 23.4 작업 결과 보고 형식

```markdown
## 작업 범위

## 변경 파일

## 구현 내용

## 검증 명령

## 검증 결과

## 남은 문제

## 다음 권장 작업
```

---

## 24. Definition of Done

기능 하나가 완료되었다고 판단하려면 다음을 모두 만족해야 한다.

- 요구사항을 충족한다.
- 입력 검증이 있다.
- 정상 흐름 테스트가 있다.
- 핵심 오류 흐름 테스트가 있다.
- 로컬 Docker 환경에서 동작한다.
- 기존 테스트가 모두 통과한다.
- API 또는 설정 변경이 문서화되어 있다.
- 비밀정보가 Git에 포함되지 않았다.
- 로그에 민감정보가 노출되지 않는다.
- CI가 통과한다.

---

## 25. 주요 위험과 대응

### 25.1 GPS 오차

대응:

- 좌표 여러 개 사용
- 이상값 제거
- 중앙값 속도
- 최소 이동거리
- 신뢰도 반환

### 25.2 평행도로와 반대편 차로

대응:

- 방향 기반 처리는 후보 축소용으로만 사용
- 실제 접근 여부는 Routing API로 검증
- 향후 Map Matching 도입 가능하도록 별도 모듈 설계

### 25.3 외부 API 장애

대응:

- 타임아웃
- 제한된 재시도
- 일부 성공 허용
- 오류 로그
- Fake Adapter 테스트

### 25.4 API 비용과 쿼터

대응:

- PostGIS로 후보를 먼저 줄임
- 후보 수 제한
- 동일 요청의 짧은 캐시 검토
- 사업자별 호출량 모니터링

### 25.5 EC2 단일 장애점

MVP에서는 수용한다.

대응:

- Docker 이미지 태그 롤백
- DB 볼륨 백업
- 배포 문서화
- Healthcheck
- 재시작 정책

---

## 26. 향후 확장 로드맵

MVP 이후 검토한다.

1. 외부 Map Matching API
2. OSRM 또는 Valhalla 자체 운영
3. 도로명과 상행·하행 추론
4. 휴게소 진입로 좌표 관리
5. 카페·편의점의 주차 가능 여부 데이터
6. 드라이브스루 매장 정제 데이터
7. 사용자 선호 기반 추천
8. 실시간 교통정보 반영
9. Redis 캐시
10. RDS 분리
11. 다중 EC2와 ALB
12. 관리자 데이터 검수 도구
13. 위치정보 보존 및 개인정보 정책 고도화

---

## 27. 최종 MVP 성공 기준

아래 시나리오가 실제 EC2 환경에서 동작하면 MVP를 완료한 것으로 본다.

```text
1. 운전자 단말이 GPS 좌표를 연속 전송한다.
2. 서버가 최근 좌표를 보관한다.
3. 서버가 이동 속도와 방향을 계산한다.
4. 서버가 PostGIS에서 주변 휴식 장소를 찾는다.
5. 서버가 거리와 방향으로 후보를 줄인다.
6. 서버가 외부 길찾기 API로 실제 ETA를 계산한다.
7. 서버가 추천 점수와 이유를 포함한 장소 목록을 반환한다.
8. 모든 서비스가 EC2의 Docker Compose에서 실행된다.
9. GitHub Actions가 테스트와 Docker 빌드를 자동 수행한다.
10. 컨테이너 이미지를 배포하고 이전 버전으로 롤백할 수 있다.
```

---

## 28. 첫 번째 실제 작업

가장 먼저 수행할 작업은 **Phase 0과 Phase 1**이다.

```text
Maven Spring Boot 골격
→ 공통 응답과 예외 처리
→ Actuator Health
→ Dockerfile.dev
→ 운영 Dockerfile
→ compose.dev.yml
→ PostGIS 연결
→ Flyway 초기화
```

이 단계에서는 GPS 알고리즘이나 지도 API를 구현하지 않는다.

먼저 다음 명령 하나로 개발 환경이 완전히 실행되는 상태를 만든다.

```bash
docker compose -f compose.dev.yml up --build
```

이 기반이 안정적으로 완성된 후 GPS 좌표 수신 기능을 구현한다.
