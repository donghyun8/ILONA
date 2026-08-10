package com.example.restplace.place.sync;

import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.place.query.NearbyPlace;
import com.example.restplace.place.query.NearbyPlaceSearchCondition;
import com.example.restplace.place.service.NearbyPlaceSearchService;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.postgresql.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.data.Offset.offset;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.NONE)
@Testcontainers
class KoreaExpresswayPlaceSyncPostgisIntegrationTest {

    private static final String SOURCE = "KOREA_EXPRESSWAY";
    private static final AtomicInteger RESPONSE_VERSION =
            new AtomicInteger(1);
    private static HttpServer apiServer;

    @Container
    static final PostgreSQLContainer POSTGIS =
            new PostgreSQLContainer(
                    DockerImageName.parse("postgis/postgis:17-3.5")
                            .asCompatibleSubstituteFor("postgres")
            )
                    .withDatabaseName("restplace_test")
                    .withUsername("restplace_test")
                    .withPassword("restplace_test");

    @BeforeAll
    static void startApiServer() throws IOException {
        apiServer = HttpServer.create(new InetSocketAddress(0), 0);
        apiServer.createContext(
                "/openapi/locationinfo/locationinfoRest",
                KoreaExpresswayPlaceSyncPostgisIntegrationTest
                        ::respond
        );
        apiServer.start();
    }

    @AfterAll
    static void stopApiServer() {
        if (apiServer != null) {
            apiServer.stop(0);
        }
    }

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", POSTGIS::getJdbcUrl);
        registry.add("spring.datasource.username", POSTGIS::getUsername);
        registry.add("spring.datasource.password", POSTGIS::getPassword);
        registry.add(
                "app.external.korea-expressway.base-url",
                () -> "http://localhost:" + apiServer.getAddress().getPort()
        );
        registry.add(
                "app.external.korea-expressway.api-key",
                () -> "test-api-key"
        );
        registry.add(
                "app.external.korea-expressway.page-size",
                () -> "100"
        );
    }

    @Autowired
    private PlaceSyncService syncService;

    @Autowired
    private NearbyPlaceSearchService searchService;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Test
    void collectsNormalizesUpsertsUpdatesAndFindsNearbyPlaces() {
        jdbcTemplate.update("DELETE FROM places");
        insertOtherSource();
        RESPONSE_VERSION.set(1);

        PlaceSyncResult first = syncService.sync(SOURCE, false);

        assertThat(first.success()).isTrue();
        assertThat(first.requestedPageCount()).isEqualTo(2);
        assertThat(first.fetchedCount()).isEqualTo(4);
        assertThat(first.normalizedCount()).isEqualTo(3);
        assertThat(first.insertedCount()).isEqualTo(2);
        assertThat(first.invalidCoordinateCount()).isEqualTo(1);
        assertThat(first.duplicateCount()).isEqualTo(1);
        assertThat(sourceCount()).isEqualTo(2);
        assertThat(jdbcTemplate.queryForObject(
                """
                SELECT COUNT(*)
                FROM places
                WHERE source = ?
                  AND category = 'REST_AREA'
                  AND active
                  AND highway_direction = 'UNKNOWN'
                  AND road_side_hint = 'UNKNOWN'
                """,
                Integer.class,
                SOURCE
        )).isEqualTo(2);
        assertCoordinates(
                "A00001",
                37.459939,
                127.042514
        );
        assertThat(otherSourceCount()).isEqualTo(1);

        List<NearbyPlace> nearby = searchService.findNearby(
                new NearbyPlaceSearchCondition(
                        37.459939,
                        127.042514,
                        20_000.0,
                        10,
                        List.of(PlaceCategory.REST_AREA)
                )
        );
        assertThat(nearby)
                .extracting(NearbyPlace::externalPlaceId)
                .startsWith("A00001");
        assertThat(nearby.getFirst().distanceMeters())
                .isCloseTo(0.0, offset(0.001));

        RESPONSE_VERSION.set(2);
        PlaceSyncResult second = syncService.sync(SOURCE, false);

        assertThat(second.insertedCount()).isZero();
        assertThat(second.updatedCount()).isEqualTo(1);
        assertThat(second.unchangedCount()).isEqualTo(1);
        assertThat(sourceCount()).isEqualTo(2);
        assertThat(jdbcTemplate.queryForObject(
                """
                SELECT name
                FROM places
                WHERE source = ? AND external_place_id = 'A00001'
                """,
                String.class,
                SOURCE
        )).isEqualTo("서울만남휴게소");
        assertCoordinates(
                "A00001",
                37.460939,
                127.043514
        );
        assertThat(otherSourceCount()).isEqualTo(1);
    }

    private void insertOtherSource() {
        jdbcTemplate.update(
                """
                INSERT INTO places (
                    source,
                    external_place_id,
                    name,
                    category,
                    geom,
                    highway_direction,
                    road_side_hint,
                    active
                )
                VALUES (
                    'OTHER_SOURCE',
                    'OTHER-1',
                    '다른 출처',
                    'REST_AREA',
                    ST_SetSRID(ST_MakePoint(127.0, 37.0), 4326)::geography,
                    'UNKNOWN',
                    'UNKNOWN',
                    TRUE
                )
                """
        );
    }

    private int sourceCount() {
        return jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM places WHERE source = ?",
                Integer.class,
                SOURCE
        );
    }

    private int otherSourceCount() {
        return jdbcTemplate.queryForObject(
                "SELECT COUNT(*) FROM places WHERE source = 'OTHER_SOURCE'",
                Integer.class
        );
    }

    private void assertCoordinates(
            String externalId,
            double latitude,
            double longitude
    ) {
        var coordinates = jdbcTemplate.queryForMap(
                """
                SELECT
                    ST_Y(geom::geometry) AS latitude,
                    ST_X(geom::geometry) AS longitude
                FROM places
                WHERE source = ? AND external_place_id = ?
                """,
                SOURCE,
                externalId
        );
        assertThat(((Number) coordinates.get("latitude")).doubleValue())
                .isEqualTo(latitude);
        assertThat(((Number) coordinates.get("longitude")).doubleValue())
                .isEqualTo(longitude);
    }

    private static void respond(HttpExchange exchange) throws IOException {
        URI requestUri = exchange.getRequestURI();
        String query = requestUri.getRawQuery();
        if (query == null || !query.contains("key=test-api-key")) {
            send(exchange, 401, "{}");
            return;
        }
        int pageNumber = query.contains("pageNo=2") ? 2 : 1;
        String body = RESPONSE_VERSION.get() == 1
                ? firstResponse(pageNumber)
                : secondResponse(pageNumber);
        send(exchange, 200, body);
    }

    private static String firstResponse(int pageNumber) {
        if (pageNumber == 2) {
            return response(
                    4,
                    2,
                    2,
                    item(
                            "A00002",
                            "죽전(서울)휴게소",
                            "37.332583",
                            "127.104397"
                    )
            );
        }
        return response(
                4,
                1,
                2,
                item(
                        "A00001",
                        "서울만남(부산)휴게소",
                        "37.459939",
                        "127.042514"
                ),
                item(
                        "A-BAD",
                        "좌표 오류 휴게소",
                        "91.0",
                        "127.0"
                ),
                item(
                        "A00001",
                        "중복 휴게소",
                        "37.459939",
                        "127.042514"
                )
        );
    }

    private static String secondResponse(int pageNumber) {
        if (pageNumber > 1) {
            return response(2, pageNumber, 1);
        }
        return response(
                2,
                1,
                1,
                item(
                        "A00001",
                        "서울만남휴게소",
                        "37.460939",
                        "127.043514"
                ),
                item(
                        "A00002",
                        "죽전(서울)휴게소",
                        "37.332583",
                        "127.104397"
                )
        );
    }

    private static String response(
            int count,
            int pageNumber,
            int totalPages,
            String... items
    ) {
        return """
                {
                  "count": %d,
                  "list": [%s],
                  "pageNo": %d,
                  "numOfRows": 100,
                  "pageSize": %d,
                  "message": "정상",
                  "code": "SUCCESS"
                }
                """.formatted(
                count,
                String.join(",", items),
                pageNumber,
                totalPages
        );
    }

    private static String item(
            String externalId,
            String name,
            String latitude,
            String longitude
    ) {
        return """
                {
                  "unitName": "%s",
                  "unitCode": "001",
                  "routeName": "경부선",
                  "routeNo": "0010",
                  "xValue": "%s",
                  "yValue": "%s",
                  "stdRestCd": "000001",
                  "serviceAreaCode": "%s"
                }
                """.formatted(name, longitude, latitude, externalId);
    }

    private static void send(
            HttpExchange exchange,
            int status,
            String body
    ) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set(
                "Content-Type",
                "application/json; charset=UTF-8"
        );
        exchange.sendResponseHeaders(status, bytes.length);
        exchange.getResponseBody().write(bytes);
        exchange.close();
    }
}
