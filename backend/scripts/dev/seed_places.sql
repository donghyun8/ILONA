-- Manual development-only sample data.
-- Run with psql against a migrated local database. This is not a Flyway migration.
INSERT INTO places (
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
    has_drive_through
)
VALUES
    (
        'DEV_SAMPLE',
        'rest-area-001',
        '개발 샘플 휴게소',
        'REST_AREA',
        ST_SetSRID(ST_MakePoint(126.9780, 37.5665), 4326)::geography,
        'DEV-1',
        'UNKNOWN',
        'UNKNOWN',
        TRUE,
        TRUE,
        FALSE
    ),
    (
        'DEV_SAMPLE',
        'shelter-001',
        '개발 샘플 졸음쉼터',
        'DROWSINESS_SHELTER',
        ST_SetSRID(ST_MakePoint(126.9825, 37.5665), 4326)::geography,
        'DEV-1',
        'UNKNOWN',
        'RIGHT',
        TRUE,
        TRUE,
        FALSE
    )
ON CONFLICT (source, external_place_id) DO UPDATE
SET
    name = EXCLUDED.name,
    category = EXCLUDED.category,
    geom = EXCLUDED.geom,
    highway_route_no = EXCLUDED.highway_route_no,
    highway_direction = EXCLUDED.highway_direction,
    road_side_hint = EXCLUDED.road_side_hint,
    is_24_hours = EXCLUDED.is_24_hours,
    has_parking = EXCLUDED.has_parking,
    has_drive_through = EXCLUDED.has_drive_through,
    active = TRUE,
    updated_at = NOW();
