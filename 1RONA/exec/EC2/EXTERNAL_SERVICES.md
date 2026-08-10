# EC2 외부 서비스 정보

실제 EC2 구현이 사용하는 외부 의존성만 정리합니다. 계정 ID, 비밀번호, API key, private key 자체는 GitLab에 올리지 않습니다.

## 1. 한국도로공사 OpenOASIS

| 항목 | 내용 |
|---|---|
| 용도 | 전국 휴게소 이름과 WGS84 좌표를 받아 PostGIS에 적재 |
| API | 휴게소 위치 조회 |
| Open API ID | 0122 |
| Base URL | `https://data.ex.co.kr` |
| Endpoint | `GET /openapi/locationinfo/locationinfoRest` |
| 인증 환경 변수 | `KOREA_EXPRESSWAY_API_KEY` |
| 실행 | `exec/EC2/source/backend/scripts/ec2/sync-places.sh` |
| 현재 적재 결과 | `KOREA_EXPRESSWAY / REST_AREA` 203건 |

가입·신청:

- 공공데이터포털: https://www.data.go.kr/data/15076687/openapi.do
- OpenOASIS API 안내: https://data.ex.co.kr/openapi/basicinfo/openApiInfoM?apiId=0122
- OpenOASIS 이용 가이드: https://data.ex.co.kr/guidedown/openoasis_guide.pdf

발급받은 key는 EC2의 `exec/EC2/source/backend/.env`에만 넣습니다. 동기화는 자동 scheduler가 아니라 명시적인 one-shot 작업입니다.

주의:

- 응답의 `xValue`는 longitude, `yValue`는 latitude입니다.
- 좌표가 없거나 범위를 벗어나거나 `(0,0)`이면 적재하지 않습니다.
- 현재 endpoint가 휴게소 데이터이므로 category는 모두 `REST_AREA`입니다.
- upsert-only이며 원본에서 사라진 기존 행을 자동 삭제하지 않습니다.

## 2. 카카오모빌리티 길찾기

| 항목 | 내용 |
|---|---|
| 용도 | 직선거리 후보 최대 5개의 실제 자동차 도로 거리와 ETA 계산 |
| 제품 | Kakao Mobility 다중 목적지 길찾기 |
| Base URL | `https://apis-navi.kakaomobility.com` |
| Endpoint | `POST /v1/destinations/directions` |
| 인증 환경 변수 | `KAKAO_MOBILITY_REST_API_KEY` |
| 공식 문서 | https://developers.kakaomobility.com/guide/navi-api/destinations |

가입·활용:

1. Kakao Developers 계정으로 application을 생성합니다.
2. 해당 application에서 사용할 수 있는 REST API key를 확인합니다.
3. Kakao Mobility 길찾기 이용 조건과 quota를 확인합니다.
4. key를 EC2 `exec/EC2/source/backend/.env`의 `KAKAO_MOBILITY_REST_API_KEY`에 저장합니다.

현재 설정은 반경 10,000m, 목적지 최대 5개, priority `TIME`, connect timeout 3초, read timeout 8초입니다. 401·403이면 key/권한, 429면 quota/rate limit, 5xx·timeout이면 외부 서비스 상태를 확인합니다.

## 3. GitLab

| 항목 | 내용 |
|---|---|
| 저장소 | `https://lab.ssafy.com/s15-webmobile3-sub1/S15P11A403.git` |
| 기준 branch | `feature/backend-edge-alignment` |
| 필요 권한 | private repository read |

HTTPS credential 또는 SSH deploy key는 서버의 credential store나 SSH directory에서 관리하고 문서·`.env`·repository에 넣지 않습니다.

## 4. AWS EC2와 Security Group

필요한 public inbound는 현재 구성 기준 TCP 22, 8080, 8989입니다.

- 22: 관리자 접속과 노트북 reverse SSH
- 8080: Orin GPS/추천 API
- 8989: Orin WSS 음성 경로

8988과 5432는 public rule을 만들지 않습니다. 자세한 source 범위와 Docker/UFW 주의사항은 `PORTING_MANUAL.md` 10절을 따릅니다.

노트북이 카페·테더링처럼 다른 네트워크로 이동하면 public IP가 바뀝니다. 22번 source를 고정 IP로 제한했다면 시연 전에 새 IP를 추가해야 합니다.

## 5. DNS와 TLS 인증서

| 항목 | 현재 값 |
|---|---|
| public hostname | `i15a403.p.ssafy.io` |
| EC2 public IPv4 | `13.124.158.105` |
| voice URL | `wss://i15a403.p.ssafy.io:8989` |
| 인증서 CN | `*.p.ssafy.io` |
| 인증서 파일 | `/opt/httpd/cert/cert.pem` |
| private key 파일 | `/opt/httpd/cert/privkey.pem` |
| chain 파일 | `/opt/httpd/cert/chain.pem` |
| 현재 확인된 만료일 | 2026-09-21 |

DNS는 hostname을 EC2 public address로 연결해야 하고, 인증서 SAN/CN은 해당 hostname과 일치해야 합니다. IP 주소로 직접 WSS를 호출하거나 TLS 검증을 끄지 않습니다.

인증서와 private key 원문은 이 제출 폴더에 포함하지 않습니다. 운영자가 별도 보안 채널로 배치하고 Apache 사용자만 읽을 수 있게 권한을 제한합니다.

## 6. 외부 서비스가 아닌 것

- 소셜 로그인은 현재 EC2 GPS/추천 API에서 사용하지 않습니다.
- Photon Cloud, 외부 code compiler는 사용하지 않습니다.
- Node.js WebRTC signaling과 coturn은 현재 WSS+reverse SSH 시연 경로에서 사용하지 않습니다.
- PostgreSQL/PostGIS와 Spring Boot는 EC2 내부 Docker 구성입니다.

