package com.example.restplace.recommendation.service;

import com.example.restplace.gps.domain.CurrentDrivingContext;
import com.example.restplace.gps.service.DrivingStateService;
import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.place.query.NearbyPlace;
import com.example.restplace.recommendation.candidate.domain.CandidateSelectionResult;
import com.example.restplace.recommendation.candidate.domain.CandidateSelectionStatus;
import com.example.restplace.recommendation.candidate.domain.DirectionBand;
import com.example.restplace.recommendation.candidate.domain.PreRoutingPlaceCandidate;
import com.example.restplace.recommendation.candidate.service.CandidateSelectionService;
import com.example.restplace.recommendation.config.RecommendationProperties;
import com.example.restplace.recommendation.domain.RecommendationStatus;
import com.example.restplace.recommendation.exception.RoutingFailureType;
import com.example.restplace.recommendation.exception.RoutingUnavailableException;
import com.example.restplace.routing.adapter.kakao.exception.KakaoRoutingErrorType;
import com.example.restplace.routing.adapter.kakao.exception.KakaoRoutingException;
import com.example.restplace.routing.domain.RouteEstimate;
import com.example.restplace.routing.domain.RoutedCandidateResult;
import com.example.restplace.routing.domain.RoutedPlaceCandidate;
import com.example.restplace.routing.service.CandidateRouteService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.stream.LongStream;

import static com.example.restplace.recommendation.candidate.support.CandidateTestData.movingContext;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.catchThrowable;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class DrivingRecommendationServiceTest {

    private static final Instant GENERATED_AT =
            Instant.parse("2026-07-30T05:00:00Z");

    private final DrivingStateService drivingStateService =
            mock(DrivingStateService.class);
    private final CandidateSelectionService candidateSelectionService =
            mock(CandidateSelectionService.class);
    private final CandidateRouteService candidateRouteService =
            mock(CandidateRouteService.class);
    private final CurrentDrivingContext context = movingContext(90.0, 1.0);
    private final DrivingRecommendationService service =
            new DrivingRecommendationService(
                    drivingStateService,
                    candidateSelectionService,
                    candidateRouteService,
                    new RecommendationProperties(3),
                    Clock.fixed(GENERATED_AT, ZoneOffset.UTC)
            );

    @BeforeEach
    void setUpContext() {
        when(drivingStateService.currentContext()).thenReturn(context);
    }

    @Test
    void noLocationSkipsRouting() {
        CandidateSelectionResult selection = emptySelection(
                CandidateSelectionStatus.NO_LOCATION
        );
        when(candidateSelectionService.selectCandidates(context))
                .thenReturn(selection);

        var result = service.recommend();

        assertThat(result.status()).isEqualTo(RecommendationStatus.NO_LOCATION);
        assertThat(result.recommendations()).isEmpty();
        verifyNoInteractions(candidateRouteService);
    }

    @Test
    void noCandidatesSkipsRouting() {
        CandidateSelectionResult selection = emptySelection(
                CandidateSelectionStatus.NO_CANDIDATES
        );
        when(candidateSelectionService.selectCandidates(context))
                .thenReturn(selection);

        var result = service.recommend();

        assertThat(result.status())
                .isEqualTo(RecommendationStatus.NO_CANDIDATES);
        assertThat(result.recommendations()).isEmpty();
        verifyNoInteractions(candidateRouteService);
    }

    @Test
    void selectedCandidatesInvokeRoutingExactlyOnce() {
        Pipeline pipeline = pipeline(
                List.of(candidate(1, 10.0, 100.0)),
                List.of(RouteEstimate.success("1", 1_000, 100))
        );

        service.recommend();

        verify(candidateRouteService, times(1))
                .routeCandidates(context, pipeline.selection());
    }

    @Test
    void readsOneContextAndPassesSameSnapshotContextToBothPhases() {
        Pipeline pipeline = pipeline(
                List.of(candidate(1, 10.0, 100.0)),
                List.of(RouteEstimate.success("1", 1_000, 100))
        );

        service.recommend();

        verify(drivingStateService, times(1)).currentContext();
        verify(candidateSelectionService, times(1))
                .selectCandidates(context);
        verify(candidateSelectionService, never()).selectCandidates();
        verify(candidateRouteService).routeCandidates(
                context,
                pipeline.selection()
        );
    }

    @Test
    void exposesOnlySuccessfulRoutes() {
        pipeline(
                List.of(
                        candidate(1, 10.0, 100.0),
                        candidate(2, 9.0, 200.0)
                ),
                List.of(
                        RouteEstimate.success("1", 1_000, 100),
                        RouteEstimate.noRoute("2", 104, "no route")
                )
        );

        var result = service.recommend();

        assertThat(result.recommendations())
                .extracting(recommendation -> recommendation.placeId())
                .containsExactly(1L);
    }

    @Test
    void partialRoutingFailureKeepsSuccessfulCandidates() {
        pipeline(
                candidates(5),
                List.of(
                        RouteEstimate.success("1", 1_000, 100),
                        RouteEstimate.noRoute("2", 104, "no route"),
                        RouteEstimate.success("3", 3_000, 300),
                        RouteEstimate.failed("4", null, "missing"),
                        RouteEstimate.success("5", 5_000, 500)
                )
        );

        var result = service.recommend();

        assertThat(result.status()).isEqualTo(RecommendationStatus.READY);
        assertThat(result.routingSuccessCount()).isEqualTo(3);
        assertThat(result.routingFailureCount()).isEqualTo(2);
        assertThat(result.recommendations()).hasSize(3);
    }

    @Test
    void allFailedRoutesReturnNoRoutableCandidates() {
        pipeline(
                candidates(2),
                List.of(
                        RouteEstimate.noRoute("1", 104, "no route"),
                        RouteEstimate.failed("2", null, "missing")
                )
        );

        var result = service.recommend();

        assertThat(result.status())
                .isEqualTo(RecommendationStatus.NO_ROUTABLE_CANDIDATES);
        assertThat(result.recommendations()).isEmpty();
    }

    @Test
    void zeroRoutingTargetsReturnNoRoutableCandidatesWithZeroCounts() {
        CandidateSelectionResult selection = selection(candidates(2), 2);
        when(candidateSelectionService.selectCandidates(context))
                .thenReturn(selection);
        when(candidateRouteService.routeCandidates(context, selection))
                .thenReturn(RoutedCandidateResult.empty(
                        CandidateSelectionStatus.SELECTED
                ));

        var result = service.recommend();

        assertThat(result.status())
                .isEqualTo(RecommendationStatus.NO_ROUTABLE_CANDIDATES);
        assertThat(result.routingRequestedCount()).isZero();
        assertThat(result.routingSuccessCount()).isZero();
        assertThat(result.routingFailureCount()).isZero();
        assertThat(result.recommendations()).isEmpty();
    }

    @Test
    void sortsByEtaAscending() {
        pipeline(
                candidates(3),
                List.of(
                        RouteEstimate.success("1", 100, 300),
                        RouteEstimate.success("2", 100, 100),
                        RouteEstimate.success("3", 100, 200)
                )
        );

        assertThat(service.recommend().recommendations())
                .extracting(recommendation -> recommendation.placeId())
                .containsExactly(2L, 3L, 1L);
    }

    @Test
    void equalEtaSortsByRoadDistanceAscending() {
        pipeline(
                candidates(3),
                List.of(
                        RouteEstimate.success("1", 300, 100),
                        RouteEstimate.success("2", 100, 100),
                        RouteEstimate.success("3", 200, 100)
                )
        );

        assertThat(service.recommend().recommendations())
                .extracting(recommendation -> recommendation.placeId())
                .containsExactly(2L, 3L, 1L);
    }

    @Test
    void equalEtaAndRoadDistanceSortByPhaseFiveScoreDescending() {
        pipeline(
                List.of(
                        candidate(1, 10.0, 100.0),
                        candidate(2, 30.0, 100.0),
                        candidate(3, 20.0, 100.0)
                ),
                equalRoutes(3, 100, 100)
        );

        assertThat(service.recommend().recommendations())
                .extracting(recommendation -> recommendation.placeId())
                .containsExactly(2L, 3L, 1L);
    }

    @Test
    void equalHigherPrioritiesThenSortByStraightDistance() {
        pipeline(
                List.of(
                        candidate(1, 10.0, 300.0),
                        candidate(2, 10.0, 100.0),
                        candidate(3, 10.0, 200.0)
                ),
                equalRoutes(3, 100, 100)
        );

        assertThat(service.recommend().recommendations())
                .extracting(recommendation -> recommendation.placeId())
                .containsExactly(2L, 3L, 1L);
    }

    @Test
    void completeTieSortsByPlaceIdAscending() {
        pipeline(
                List.of(
                        candidate(3, 10.0, 100.0),
                        candidate(1, 10.0, 100.0),
                        candidate(2, 10.0, 100.0)
                ),
                List.of(
                        RouteEstimate.success("3", 100, 100),
                        RouteEstimate.success("1", 100, 100),
                        RouteEstimate.success("2", 100, 100)
                )
        );

        assertThat(service.recommend().recommendations())
                .extracting(recommendation -> recommendation.placeId())
                .containsExactly(1L, 2L, 3L);
    }

    @Test
    void fiveSuccessfulRoutesReturnOnlyTopThree() {
        pipeline(candidates(5), equalRoutes(5, 100, 100));

        assertThat(service.recommend().recommendations()).hasSize(3);
    }

    @Test
    void twoSuccessfulRoutesReturnExactlyTwo() {
        pipeline(candidates(2), equalRoutes(2, 100, 100));

        assertThat(service.recommend().recommendations()).hasSize(2);
    }

    @ParameterizedTest
    @CsvSource({"0,0", "1,1", "60,1", "61,2", "682,12"})
    void roundsEtaSecondsUpToMinutes(long seconds, long expectedMinutes) {
        pipeline(
                List.of(candidate(1, 10.0, 100.0)),
                List.of(RouteEstimate.success("1", 100, seconds))
        );

        assertThat(service.recommend().recommendations().getFirst().etaMinutes())
                .isEqualTo(expectedMinutes);
    }

    @Test
    void ranksAreConsecutiveFromOne() {
        pipeline(candidates(3), equalRoutes(3, 100, 100));

        assertThat(service.recommend().recommendations())
                .extracting(recommendation -> recommendation.rank())
                .containsExactly(1, 2, 3);
    }

    @Test
    void forwardCandidateWithAppliedDirectionIncludesReason() {
        pipeline(
                List.of(candidate(
                        1,
                        10.0,
                        100.0,
                        DirectionBand.FORWARD,
                        true,
                        "TEST"
                )),
                List.of(RouteEstimate.success("1", 100, 61))
        );

        assertThat(service.recommend().recommendations().getFirst().reasons())
                .contains("현재 진행 방향과 가까움");
    }

    @Test
    void directionReasonRequiresActualDirectionApplication() {
        pipeline(
                List.of(candidate(
                        1,
                        10.0,
                        100.0,
                        DirectionBand.FORWARD,
                        false,
                        "TEST"
                )),
                List.of(RouteEstimate.success("1", 100, 61))
        );

        assertThat(service.recommend().recommendations().getFirst().reasons())
                .doesNotContain("현재 진행 방향과 가까움");
    }

    @Test
    void expresswayPlaceIncludesOfficialReasonAndAtMostThreeReasons() {
        pipeline(
                List.of(candidate(
                        1,
                        10.0,
                        100.0,
                        DirectionBand.FORWARD,
                        true,
                        "KOREA_EXPRESSWAY"
                )),
                List.of(RouteEstimate.success("1", 100, 61))
        );

        assertThat(service.recommend().recommendations().getFirst().reasons())
                .containsExactly(
                        "자동차로 약 2분 거리",
                        "현재 진행 방향과 가까움",
                        "한국도로공사 공식 휴게소"
                );
    }

    @Test
    void resultAndReasonListsAreImmutable() {
        pipeline(
                List.of(candidate(1, 10.0, 100.0)),
                List.of(RouteEstimate.success("1", 100, 100))
        );
        var result = service.recommend();

        assertThatThrownBy(() -> result.recommendations().clear())
                .isInstanceOf(UnsupportedOperationException.class);
        assertThatThrownBy(
                () -> result.recommendations().getFirst().reasons().clear()
        ).isInstanceOf(UnsupportedOperationException.class);
    }

    @Test
    void metadataCountsPreserveAllInvariants() {
        Pipeline pipeline = pipeline(
                candidates(5),
                List.of(
                        RouteEstimate.success("1", 100, 100),
                        RouteEstimate.success("2", 200, 200),
                        RouteEstimate.success("3", 300, 300),
                        RouteEstimate.failed("4", null, "failed"),
                        RouteEstimate.noRoute("5", 104, "no route")
                ),
                7
        );

        var result = service.recommend();

        assertThat(result.generatedAt()).isEqualTo(GENERATED_AT);
        assertThat(result.searchedCandidateCount()).isEqualTo(7);
        assertThat(result.preRoutingCandidateCount()).isEqualTo(5);
        assertThat(result.routingRequestedCount()).isEqualTo(5);
        assertThat(result.routingSuccessCount()
                + result.routingFailureCount())
                .isEqualTo(result.routingRequestedCount());
        assertThat(result.routingRequestedCount()).isLessThanOrEqualTo(5);
        assertThat(result.recommendations().size()).isLessThanOrEqualTo(3);
        assertThat(result.recommendations().size())
                .isLessThanOrEqualTo(result.routingSuccessCount());
        verify(candidateRouteService).routeCandidates(
                context,
                pipeline.selection()
        );
    }

    @Test
    void wholeRoutingFailureBecomesSafeUnavailableException() {
        CandidateSelectionResult selection = selection(candidates(1), 1);
        when(candidateSelectionService.selectCandidates(context))
                .thenReturn(selection);
        when(candidateRouteService.routeCandidates(context, selection))
                .thenThrow(new KakaoRoutingException(
                        KakaoRoutingErrorType.TIMEOUT
                ));

        assertThatThrownBy(service::recommend)
                .isInstanceOf(RoutingUnavailableException.class)
                .hasMessage("Routing service is unavailable.")
                .hasMessageNotContaining("TIMEOUT");
    }

    @ParameterizedTest
    @CsvSource({
            "RATE_LIMITED, RATE_LIMITED",
            "MISSING_API_KEY, AUTHENTICATION_FAILED",
            "AUTHENTICATION_FAILED, AUTHENTICATION_FAILED",
            "REMOTE_SERVER_ERROR, TEMPORARY",
            "TIMEOUT, TEMPORARY",
            "MALFORMED_RESPONSE, TEMPORARY",
            "INVALID_REQUEST, TEMPORARY"
    })
    void classifiesRoutingFailureWithoutExposingProviderDetail(
            KakaoRoutingErrorType errorType,
            RoutingFailureType expected
    ) {
        CandidateSelectionResult selection = selection(candidates(1), 1);
        when(candidateSelectionService.selectCandidates(context))
                .thenReturn(selection);
        when(candidateRouteService.routeCandidates(context, selection))
                .thenThrow(new KakaoRoutingException(errorType));

        Throwable thrown = catchThrowable(service::recommend);

        assertThat(thrown).isInstanceOf(RoutingUnavailableException.class);
        assertThat(((RoutingUnavailableException) thrown).failureType())
                .isEqualTo(expected);
    }

    private Pipeline pipeline(
            List<PreRoutingPlaceCandidate> candidates,
            List<RouteEstimate> routes
    ) {
        return pipeline(candidates, routes, candidates.size());
    }

    private Pipeline pipeline(
            List<PreRoutingPlaceCandidate> candidates,
            List<RouteEstimate> routes,
            int originalCount
    ) {
        CandidateSelectionResult selection = selection(
                candidates,
                originalCount
        );
        List<RoutedPlaceCandidate> routedCandidates = LongStream.range(
                        0,
                        candidates.size()
                )
                .mapToObj(index -> new RoutedPlaceCandidate(
                        candidates.get(Math.toIntExact(index)),
                        routes.get(Math.toIntExact(index))
                ))
                .toList();
        int successCount = Math.toIntExact(
                routedCandidates.stream()
                        .filter(candidate -> candidate.route().successful())
                        .count()
        );
        RoutedCandidateResult routed = new RoutedCandidateResult(
                CandidateSelectionStatus.SELECTED,
                routedCandidates.size(),
                successCount,
                routedCandidates.size() - successCount,
                routedCandidates
        );
        when(candidateSelectionService.selectCandidates(context))
                .thenReturn(selection);
        when(candidateRouteService.routeCandidates(context, selection))
                .thenReturn(routed);
        return new Pipeline(selection, routed);
    }

    private CandidateSelectionResult selection(
            List<PreRoutingPlaceCandidate> candidates,
            int originalCount
    ) {
        int directionAppliedCount = Math.toIntExact(
                candidates.stream()
                        .filter(PreRoutingPlaceCandidate::directionApplied)
                        .count()
        );
        return new CandidateSelectionResult(
                CandidateSelectionStatus.SELECTED,
                directionAppliedCount > 0,
                directionAppliedCount > 0,
                directionAppliedCount,
                20_000.0,
                100,
                15,
                originalCount,
                candidates.size(),
                candidates
        );
    }

    private CandidateSelectionResult emptySelection(
            CandidateSelectionStatus status
    ) {
        return CandidateSelectionResult.empty(
                status,
                false,
                20_000.0,
                100,
                15
        );
    }

    private List<PreRoutingPlaceCandidate> candidates(int count) {
        return LongStream.rangeClosed(1, count)
                .mapToObj(id -> candidate(id, 100.0 - id, id * 100.0))
                .toList();
    }

    private List<RouteEstimate> equalRoutes(
            int count,
            long roadDistance,
            long duration
    ) {
        return LongStream.rangeClosed(1, count)
                .mapToObj(id -> RouteEstimate.success(
                        Long.toString(id),
                        roadDistance,
                        duration
                ))
                .toList();
    }

    private PreRoutingPlaceCandidate candidate(
            long id,
            double priorityScore,
            double straightDistance
    ) {
        return candidate(
                id,
                priorityScore,
                straightDistance,
                DirectionBand.UNKNOWN,
                false,
                "TEST"
        );
    }

    private PreRoutingPlaceCandidate candidate(
            long id,
            double priorityScore,
            double straightDistance,
            DirectionBand directionBand,
            boolean directionApplied,
            String source
    ) {
        NearbyPlace place = new NearbyPlace(
                id,
                source,
                "external-" + id,
                "장소 " + id,
                PlaceCategory.REST_AREA,
                37.0 + id * 0.001,
                127.0 + id * 0.001,
                null,
                "UNKNOWN",
                "UNKNOWN",
                false,
                true,
                false,
                true,
                Instant.EPOCH,
                Instant.EPOCH,
                straightDistance
        );
        return new PreRoutingPlaceCandidate(
                place,
                directionApplied ? 90.0 : null,
                directionApplied ? 0.0 : null,
                directionBand,
                directionApplied ? 1.0 : null,
                directionApplied,
                45.0,
                30.0,
                directionApplied ? 20.0 : 0.0,
                priorityScore
        );
    }

    private record Pipeline(
            CandidateSelectionResult selection,
            RoutedCandidateResult routed
    ) {
    }
}
