package com.example.restplace.place.mapper;

import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.place.query.NearbyPlace;
import com.example.restplace.place.query.NearbyPlaceSearchCondition;
import com.example.restplace.place.service.NearbyPlaceSearchService;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.jdbc.Sql;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.postgresql.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.assertj.core.data.Offset.offset;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.NONE)
@Testcontainers
@Sql(
        scripts = "/sql/places-test-data.sql",
        executionPhase = Sql.ExecutionPhase.BEFORE_TEST_METHOD
)
class PlaceMapperPostgisIntegrationTest {

    private static final double ORIGIN_LATITUDE = 37.5665;
    private static final double ORIGIN_LONGITUDE = 126.9780;

    @Container
    static final PostgreSQLContainer POSTGIS =
            new PostgreSQLContainer(
                    DockerImageName.parse("postgis/postgis:17-3.5")
                            .asCompatibleSubstituteFor("postgres")
            )
                    .withDatabaseName("restplace_test")
                    .withUsername("restplace_test")
                    .withPassword("restplace_test");

    @DynamicPropertySource
    static void databaseProperties(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", POSTGIS::getJdbcUrl);
        registry.add("spring.datasource.username", POSTGIS::getUsername);
        registry.add("spring.datasource.password", POSTGIS::getPassword);
    }

    @Autowired
    private PlaceMapper placeMapper;

    @Autowired
    private NearbyPlaceSearchService searchService;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Test
    void appliesPostgisSchemaMigrationsAndReferenceData() {
        assertThat(jdbcTemplate.queryForObject(
                "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'postgis')",
                Boolean.class
        )).isTrue();
        assertThat(jdbcTemplate.queryForList(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name IN ('place_types', 'places')
                ORDER BY table_name
                """,
                String.class
        )).containsExactly("place_types", "places");

        var geography = jdbcTemplate.queryForMap(
                """
                SELECT f_geography_column, srid, type
                FROM geography_columns
                WHERE f_table_name = 'places'
                """
        );
        assertThat(geography.get("f_geography_column")).isEqualTo("geom");
        assertThat(((Number) geography.get("srid")).intValue()).isEqualTo(4326);
        assertThat(geography.get("type")).isEqualTo("Point");

        assertThat(jdbcTemplate.queryForList(
                """
                SELECT version
                FROM flyway_schema_history
                WHERE success = TRUE
                ORDER BY installed_rank
                """,
                String.class
        )).containsExactly("1", "2", "3");

        assertThat(jdbcTemplate.queryForList(
                "SELECT code FROM place_types ORDER BY code",
                String.class
        )).containsExactly(
                "CAFE",
                "CONVENIENCE_STORE",
                "DROWSINESS_SHELTER",
                "PARKING",
                "REST_AREA"
        );
    }

    @Test
    void createsSpatialAndSearchIndexes() {
        List<String> names = jdbcTemplate.queryForList(
                """
                SELECT indexname
                FROM pg_indexes
                WHERE tablename = 'places'
                ORDER BY indexname
                """,
                String.class
        );
        assertThat(names).contains(
                "idx_places_active_geom",
                "idx_places_active_category",
                "idx_places_active_highway_route_direction"
        );
        String spatialDefinition = jdbcTemplate.queryForObject(
                """
                SELECT indexdef
                FROM pg_indexes
                WHERE tablename = 'places'
                  AND indexname = 'idx_places_active_geom'
                """,
                String.class
        );
        assertThat(spatialDefinition)
                .containsIgnoringCase("USING gist")
                .containsIgnoringCase("WHERE (active = true)");
    }

    @Test
    void gistIndexCanSupportRadiusPredicate() {
        jdbcTemplate.execute("SET enable_seqscan = off");
        try {
            List<String> plan = jdbcTemplate.queryForList(
                    """
                    EXPLAIN
                    SELECT id
                    FROM places
                    WHERE active = TRUE
                      AND ST_DWithin(
                          geom,
                          ST_SetSRID(
                              ST_MakePoint(126.9780, 37.5665),
                              4326
                          )::geography,
                          1000
                      )
                    """,
                    String.class
            );

            assertThat(String.join("\n", plan))
                    .contains("idx_places_active_geom");
        } finally {
            jdbcTemplate.execute("RESET enable_seqscan");
        }
    }

    @Test
    void findsOnlyPlacesInsideRadiusOrderedByDistanceAndId() {
        List<NearbyPlace> found = searchService.findNearby(
                condition(1_000.1, 100, List.of())
        );

        assertThat(found)
                .extracting(NearbyPlace::id)
                .containsExactly(1000L, 1001L, 1002L, 1003L, 1006L);
        assertThat(found)
                .extracting(NearbyPlace::id)
                .doesNotContain(1004L, 1005L);
        assertThat(found)
                .extracting(NearbyPlace::distanceMeters)
                .isSorted()
                .allSatisfy(distance -> assertThat(distance).isNotNegative());
        assertThat(found.get(1).distanceMeters())
                .isCloseTo(100.0, offset(0.1));
        assertThat(found.get(2).distanceMeters())
                .isCloseTo(500.0, offset(0.1));
        assertThat(found.get(4).distanceMeters())
                .isCloseTo(1_000.0, offset(0.1));
    }

    @Test
    void returnsCoordinatesWithoutSwappingLatitudeAndLongitude() {
        NearbyPlace origin = placeMapper.findNearby(
                condition(1.0, 10, List.of())
        ).getFirst();

        assertThat(origin.latitude())
                .isCloseTo(ORIGIN_LATITUDE, offset(0.0000001));
        assertThat(origin.longitude())
                .isCloseTo(ORIGIN_LONGITUDE, offset(0.0000001));
        assertThat(origin.distanceMeters()).isCloseTo(0.0, offset(0.001));
    }

    @Test
    void includesPlaceAtRadiusBoundary() {
        List<NearbyPlace> found = placeMapper.findNearby(
                condition(1_000.0, 100, List.of())
        );

        NearbyPlace boundary = found.stream()
                .filter(place -> place.id() == 1006L)
                .findFirst()
                .orElseThrow();
        assertThat(boundary.distanceMeters())
                .isCloseTo(1_000.0, offset(0.1));
    }

    @Test
    void appliesCategoryFilterAndActivePlaceTypeFilter() {
        List<NearbyPlace> restAreas = placeMapper.findNearby(
                condition(1_000.1, 100, List.of(PlaceCategory.REST_AREA))
        );
        assertThat(restAreas)
                .extracting(NearbyPlace::id)
                .containsExactly(1000L, 1002L);

        jdbcTemplate.update(
                "UPDATE place_types SET active = FALSE WHERE code = 'CAFE'"
        );
        List<NearbyPlace> allActiveTypes = placeMapper.findNearby(
                condition(1_000.1, 100, List.of())
        );
        assertThat(allActiveTypes)
                .extracting(NearbyPlace::id)
                .doesNotContain(1003L);
    }

    @Test
    void nullAndEmptyCategoryFiltersBothSearchAllTypes() {
        var nullFilter = new NearbyPlaceSearchCondition(
                ORIGIN_LATITUDE,
                ORIGIN_LONGITUDE,
                1_000.1,
                100,
                null
        );
        var emptyFilter = condition(1_000.1, 100, List.of());

        assertThat(placeMapper.findNearby(nullFilter))
                .extracting(NearbyPlace::id)
                .containsExactlyElementsOf(
                        placeMapper.findNearby(emptyFilter).stream()
                                .map(NearbyPlace::id)
                                .toList()
                );
    }

    @Test
    void appliesLimitAfterDistanceOrdering() {
        List<NearbyPlace> found = placeMapper.findNearby(
                condition(1_000.1, 2, List.of())
        );

        assertThat(found)
                .extracting(NearbyPlace::id)
                .containsExactly(1000L, 1001L);
    }

    @Test
    void returnsEmptyListWhenNoPlaceIsInsideRadius() {
        var distant = new NearbyPlaceSearchCondition(
                35.1796,
                129.0756,
                100,
                10,
                List.of()
        );

        assertThat(placeMapper.findNearby(distant)).isEmpty();
    }

    @Test
    void enforcesRequiredFieldsAndCategoryForeignKey() {
        assertThatThrownBy(() -> insertPlace(
                "unknown-category",
                "테스트 장소",
                "UNKNOWN_CATEGORY"
        )).isInstanceOf(DataIntegrityViolationException.class);
        assertThatThrownBy(() -> insertPlace(
                "null-name",
                null,
                "REST_AREA"
        )).isInstanceOf(DataIntegrityViolationException.class);
    }

    @Test
    void enforcesNonNullExternalIdUniquenessAndDocumentsNullPolicy() {
        assertThatThrownBy(() -> insertPlace(
                "origin",
                "중복 장소",
                "REST_AREA"
        )).isInstanceOf(DataIntegrityViolationException.class);

        int first = insertPlace(null, "외부 ID 없는 장소 A", "REST_AREA");
        int second = insertPlace(null, "외부 ID 없는 장소 B", "REST_AREA");
        assertThat(first).isEqualTo(1);
        assertThat(second).isEqualTo(1);
    }

    private NearbyPlaceSearchCondition condition(
            double radiusMeters,
            int limit,
            List<PlaceCategory> categories
    ) {
        return new NearbyPlaceSearchCondition(
                ORIGIN_LATITUDE,
                ORIGIN_LONGITUDE,
                radiusMeters,
                limit,
                categories
        );
    }

    private int insertPlace(
            String externalPlaceId,
            String name,
            String category
    ) {
        return jdbcTemplate.update(
                """
                INSERT INTO places (
                    source,
                    external_place_id,
                    name,
                    category,
                    geom
                )
                VALUES (
                    'TEST',
                    ?,
                    ?,
                    ?,
                    ST_SetSRID(
                        ST_MakePoint(126.9780, 37.5665),
                        4326
                    )::geography
                )
                """,
                externalPlaceId,
                name,
                category
        );
    }
}
