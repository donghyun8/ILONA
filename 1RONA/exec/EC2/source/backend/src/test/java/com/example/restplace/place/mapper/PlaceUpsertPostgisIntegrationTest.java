package com.example.restplace.place.mapper;

import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.place.query.NearbyPlace;
import com.example.restplace.place.query.NearbyPlaceSearchCondition;
import com.example.restplace.place.service.NearbyPlaceSearchService;
import com.example.restplace.place.sync.PlaceBatchUpsertWriter;
import com.example.restplace.place.sync.PlaceUpsertCandidate;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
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
        statements = "DELETE FROM places",
        executionPhase = Sql.ExecutionPhase.BEFORE_TEST_METHOD
)
class PlaceUpsertPostgisIntegrationTest {

    private static final double LATITUDE = 37.459939;
    private static final double LONGITUDE = 127.042514;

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
    private PlaceBatchUpsertWriter writer;

    @Autowired
    private NearbyPlaceSearchService searchService;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Test
    void insertsSkipsUnchangedUpdatesAndRemainsSearchable() {
        PlaceUpsertCandidate original = place(
                "A00001",
                "서울만남(부산)휴게소",
                LATITUDE,
                LONGITUDE
        );

        var inserted = writer.writeChunk(List.of(original));
        var unchanged = writer.writeChunk(List.of(original));
        PlaceUpsertCandidate changed = place(
                "A00001",
                "서울만남휴게소",
                LATITUDE + 0.001,
                LONGITUDE + 0.001
        );
        var updated = writer.writeChunk(List.of(changed));

        assertThat(inserted).hasSize(1);
        assertThat(inserted.getFirst().inserted()).isTrue();
        assertThat(unchanged).isEmpty();
        assertThat(updated).hasSize(1);
        assertThat(updated.getFirst().inserted()).isFalse();
        assertThat(jdbcTemplate.queryForObject(
                """
                SELECT COUNT(*)
                FROM places
                WHERE source = 'KOREA_EXPRESSWAY'
                  AND external_place_id = 'A00001'
                """,
                Integer.class
        )).isEqualTo(1);

        List<NearbyPlace> nearby = searchService.findNearby(
                new NearbyPlaceSearchCondition(
                        changed.latitude(),
                        changed.longitude(),
                        10.0,
                        10,
                        List.of(PlaceCategory.REST_AREA)
                )
        );
        assertThat(nearby).hasSize(1);
        assertThat(nearby.getFirst().name())
                .isEqualTo("서울만남휴게소");
        assertThat(nearby.getFirst().distanceMeters())
                .isCloseTo(0.0, offset(0.001));
    }

    @Test
    void rollsBackWholeChunkWhenOneRecordViolatesConstraint() {
        PlaceUpsertCandidate valid = place(
                "A00001",
                "정상 휴게소",
                LATITUDE,
                LONGITUDE
        );
        PlaceUpsertCandidate invalid = place(
                "A00002",
                null,
                LATITUDE,
                LONGITUDE
        );

        assertThatThrownBy(
                () -> writer.writeChunk(List.of(valid, invalid))
        ).isInstanceOf(RuntimeException.class);
        assertThat(jdbcTemplate.queryForObject(
                """
                SELECT COUNT(*)
                FROM places
                WHERE source = 'KOREA_EXPRESSWAY'
                """,
                Integer.class
        )).isZero();
    }

    private PlaceUpsertCandidate place(
            String externalId,
            String name,
            double latitude,
            double longitude
    ) {
        return new PlaceUpsertCandidate(
                "KOREA_EXPRESSWAY",
                externalId,
                name,
                PlaceCategory.REST_AREA,
                latitude,
                longitude,
                "0010",
                "UNKNOWN",
                "UNKNOWN",
                false,
                false,
                false
        );
    }
}
