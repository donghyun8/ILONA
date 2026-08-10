# DB 덤프

`restplace_latest.sql`은 2026-08-09 현재 EC2의 `restplace-ec2-postgis-1` 컨테이너에서 생성한 plain SQL dump입니다.

포함 범위:

- PostgreSQL 스키마와 Flyway 이력 3건
- PostGIS image에 설치된 postgis, postgis_topology, postgis_tiger_geocoder와 관련 extension 선언
- `place_types` 기준 데이터
- `places`의 한국도로공사 휴게소 203건
- index, constraint, identity sequence

비밀번호와 외부 API 키는 DB에 저장되지 않으며 덤프에도 포함되지 않습니다. 실행 중 GPS 버퍼와 추천 snapshot은 Spring Boot 프로세스 메모리 데이터이므로 덤프 대상이 아닙니다.

## 복원

저장소 루트에서 실행합니다.

```bash
cd exec/EC2/source/backend
cp .env.ec2.example .env
# .env의 DB_PASSWORD와 외부 API 키를 실제 값으로 수정

docker compose --env-file .env -f compose.ec2-draft.yml up -d postgis
docker compose --env-file .env -f compose.ec2-draft.yml exec -T postgis \
  sh -c 'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
  < ../../database/restplace_latest.sql

docker compose --env-file .env -f compose.ec2-draft.yml up -d app
bash scripts/ec2/verify.sh
```

같은 DB에 복원하면 dump의 `DROP ... IF EXISTS`가 기존 프로젝트 테이블과 데이터를 교체합니다. 다른 서비스가 같은 DB를 공유하는 환경에서는 실행하지 마십시오.

복원 대신 최신 한국도로공사 데이터를 다시 받고 싶다면 app과 DB 배포 후 다음 명령을 한 번 실행합니다.

```bash
cd exec/EC2/source/backend
bash scripts/ec2/sync-places.sh
```

이 동기화는 `KOREA_EXPRESSWAY_API_KEY`와 외부 네트워크가 필요하고 upsert-only로 동작합니다.
