DELETE FROM places;

UPDATE place_types
SET active = TRUE,
    updated_at = NOW();

WITH origin AS (
    SELECT ST_SetSRID(
        ST_MakePoint(126.9780, 37.5665),
        4326
    )::geography AS point
)
INSERT INTO places (
    id,
    source,
    external_place_id,
    name,
    category,
    geom,
    highway_route_no,
    highway_direction,
    road_side_hint,
    is_24_hours,
    has_parking,
    has_drive_through,
    active
)
SELECT
    sample.id,
    'TEST',
    sample.external_place_id,
    sample.name,
    sample.category,
    ST_Project(origin.point, sample.distance_meters, radians(90.0)),
    'TEST-1',
    'UNKNOWN',
    'UNKNOWN',
    sample.is_24_hours,
    sample.has_parking,
    FALSE,
    sample.active
FROM origin
CROSS JOIN (
    VALUES
        (1000::BIGINT, 'origin', '기준점 장소', 'REST_AREA', 0.0, TRUE, TRUE, TRUE),
        (1001::BIGINT, 'east-100m', '동쪽 100m 졸음쉼터', 'DROWSINESS_SHELTER', 100.0, TRUE, TRUE, TRUE),
        (1002::BIGINT, 'east-500m-a', '동쪽 500m 휴게소 A', 'REST_AREA', 500.0, FALSE, TRUE, TRUE),
        (1003::BIGINT, 'east-500m-b', '동쪽 500m 카페 B', 'CAFE', 500.0, FALSE, FALSE, TRUE),
        (1004::BIGINT, 'east-1500m', '반경 밖 주차장', 'PARKING', 1500.0, FALSE, TRUE, TRUE),
        (1005::BIGINT, 'east-200m-inactive', '비활성 장소', 'REST_AREA', 200.0, FALSE, TRUE, FALSE),
        (1006::BIGINT, 'east-1000m-boundary', '반경 경계 편의점', 'CONVENIENCE_STORE', 1000.0, TRUE, TRUE, TRUE)
) AS sample(
    id,
    external_place_id,
    name,
    category,
    distance_meters,
    is_24_hours,
    has_parking,
    active
);
