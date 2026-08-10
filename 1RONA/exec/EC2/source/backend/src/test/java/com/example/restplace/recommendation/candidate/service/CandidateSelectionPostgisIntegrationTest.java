package com.example.restplace.recommendation.candidate.service;

import com.example.restplace.gps.domain.CurrentDrivingContext;
import com.example.restplace.gps.domain.DrivingState;
import com.example.restplace.gps.domain.GpsLocation;
import com.example.restplace.gps.service.DrivingStateService;
import com.example.restplace.recommendation.candidate.domain.CandidateSelectionResult;
import com.example.restplace.recommendation.candidate.domain.DirectionBand;
import com.example.restplace.recommendation.candidate.domain.PreRoutingPlaceCandidate;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.context.jdbc.Sql;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.postgresql.PostgreSQLContainer;
import org.testcontainers.utility.DockerImageName;

import java.math.BigDecimal;
import java.time.Instant;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.data.Offset.offset;
import static org.mockito.Mockito.when;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.NONE)
@Testcontainers
@Sql(
        scripts = "/sql/candidate-selection-test-data.sql",
        executionPhase = Sql.ExecutionPhase.BEFORE_TEST_METHOD
)
class CandidateSelectionPostgisIntegrationTest {

    private static final double ORIGIN_LATITUDE = 37.5665;
    private static final double ORIGIN_LONGITUDE = 126.9780;
    private static final Instant RECORDED_AT =
            Instant.parse("2026-07-30T00:00:00Z");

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

    @MockitoBean
    private DrivingStateService drivingStateService;

    @Autowired
    private CandidateSelectionService candidateSelectionService;

    @Test
    void classifiesPostgisCandidatesAndPrioritizesForwardOverSameDistanceRear() {
        when(drivingStateService.currentContext())
                .thenReturn(context(90.0, false, 1.0));

        var result = candidateSelectionService.selectCandidates();

        var forward = candidate(result, 2000L);
        var side = candidate(result, 2001L);
        var rear = candidate(result, 2002L);
        var closeRear = candidate(result, 2004L);

        assertThat(forward.directionBand()).isEqualTo(DirectionBand.FORWARD);
        assertThat(side.directionBand()).isEqualTo(DirectionBand.SIDE);
        assertThat(rear.directionBand()).isEqualTo(DirectionBand.REAR);
        assertThat(forward.candidatePriorityScore())
                .isGreaterThan(side.candidatePriorityScore());
        assertThat(side.candidatePriorityScore())
                .isGreaterThan(rear.candidatePriorityScore());
        assertThat(result.candidates().indexOf(forward))
                .isLessThan(result.candidates().indexOf(rear));
        assertThat(closeRear).isNotNull();
        assertThat(closeRear.straightDistanceMeters())
                .isCloseTo(500.0, offset(0.2));
        assertThat(forward.straightDistanceMeters())
                .isCloseTo(1_000.0, offset(0.2));
        assertThat(forward.place().latitude())
                .isCloseTo(ORIGIN_LATITUDE, offset(0.001));
        assertThat(forward.place().longitude())
                .isGreaterThan(ORIGIN_LONGITUDE);
    }

    @Test
    void confidenceZeroUsesTypeDistanceAndKeepsRearCandidates() {
        when(drivingStateService.currentContext())
                .thenReturn(context(90.0, false, 0.0));

        var result = candidateSelectionService.selectCandidates();

        assertThat(candidate(result, 2000L).directionContribution()).isZero();
        assertThat(candidate(result, 2001L).directionContribution()).isZero();
        assertThat(candidate(result, 2002L).directionContribution()).isZero();
        assertThat(candidate(result, 2004L)).isNotNull();
        assertThat(result.candidates().indexOf(candidate(result, 2004L)))
                .isLessThan(result.candidates().indexOf(candidate(result, 2000L)));
    }

    @Test
    void searchesAtMostOneHundredAndReturnsAtMostFifteenCandidates() {
        when(drivingStateService.currentContext())
                .thenReturn(context(90.0, false, 1.0));

        var result = candidateSelectionService.selectCandidates();

        assertThat(result.searchLimit()).isEqualTo(100);
        assertThat(result.originalCandidateCount()).isEqualTo(26);
        assertThat(result.routingCandidateLimit()).isEqualTo(15);
        assertThat(result.selectedCandidateCount()).isEqualTo(15);
        assertThat(result.candidates()).hasSize(15);
    }

    private PreRoutingPlaceCandidate candidate(
            CandidateSelectionResult result,
            long id
    ) {
        return result.candidates().stream()
                .filter(candidate -> candidate.place().id() == id)
                .findFirst()
                .orElseThrow();
    }

    private CurrentDrivingContext context(
            Double bearingDegrees,
            boolean stationary,
            double confidence
    ) {
        DrivingState state = DrivingState.ready(
                stationary ? 0.0 : 10.0,
                bearingDegrees,
                stationary,
                confidence,
                new DrivingState.Counts(5, 5, 5, 5, 0, 4, 4, 0),
                4.0,
                4.0,
                RECORDED_AT
        );
        return new CurrentDrivingContext(
                new GpsLocation(
                        BigDecimal.valueOf(ORIGIN_LATITUDE),
                        BigDecimal.valueOf(ORIGIN_LONGITUDE),
                        RECORDED_AT,
                        BigDecimal.valueOf(5.0)
                ),
                state
        );
    }
}
