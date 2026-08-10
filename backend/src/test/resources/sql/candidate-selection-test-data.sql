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
    highway_direction,
    road_side_hint,
    active
)
SELECT
    sample.id,
    'CANDIDATE_TEST',
    sample.external_place_id,
    sample.name,
    sample.category,
    ST_Project(
        origin.point,
        sample.distance_meters,
        radians(sample.bearing_degrees)
    ),
    'UNKNOWN',
    'UNKNOWN',
    TRUE
FROM origin
CROSS JOIN (
    VALUES
        (2000::BIGINT, 'forward-1km', '전방 1km 휴게소', 'REST_AREA', 1000.0, 90.0),
        (2001::BIGINT, 'side-1km', '측면 1km 휴게소', 'REST_AREA', 1000.0, 0.0),
        (2002::BIGINT, 'rear-1km', '후방 1km 휴게소', 'REST_AREA', 1000.0, 270.0),
        (2003::BIGINT, 'forward-5km', '전방 5km 주차장', 'PARKING', 5000.0, 90.0),
        (2004::BIGINT, 'rear-500m', '후방 500m 휴게소', 'REST_AREA', 500.0, 270.0),
        (2005::BIGINT, 'forward-800m', '전방 800m 졸음쉼터', 'DROWSINESS_SHELTER', 800.0, 90.0)
) AS sample(
    id,
    external_place_id,
    name,
    category,
    distance_meters,
    bearing_degrees
);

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
    highway_direction,
    road_side_hint,
    active
)
SELECT
    2100 + series.value,
    'CANDIDATE_TEST',
    'supplemental-' || series.value,
    '추가 후보 ' || series.value,
    'CONVENIENCE_STORE',
    ST_Project(
        origin.point,
        2000.0 + series.value * 100.0,
        radians(180.0)
    ),
    'UNKNOWN',
    'UNKNOWN',
    TRUE
FROM origin
CROSS JOIN generate_series(1, 20) AS series(value);
