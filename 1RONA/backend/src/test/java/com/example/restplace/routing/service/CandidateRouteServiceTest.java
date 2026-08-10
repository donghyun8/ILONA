package com.example.restplace.routing.service;

import com.example.restplace.recommendation.candidate.domain.CandidateSelectionResult;
import com.example.restplace.recommendation.candidate.domain.CandidateSelectionStatus;
import com.example.restplace.recommendation.candidate.domain.DirectionBand;
import com.example.restplace.recommendation.candidate.domain.PreRoutingPlaceCandidate;
import com.example.restplace.routing.adapter.kakao.KakaoMobilityRoutingProperties;
import com.example.restplace.routing.adapter.kakao.KakaoRoutingPriority;
import com.example.restplace.routing.domain.RouteBatchResult;
import com.example.restplace.routing.domain.RouteEstimate;
import com.example.restplace.routing.port.RouteCalculationPort;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.net.URI;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.stream.LongStream;

import static com.example.restplace.recommendation.candidate.support.CandidateTestData.movingContext;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.noLocationContext;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.place;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class CandidateRouteServiceTest {

    private final RouteCalculationPort port = mock(RouteCalculationPort.class);
    private final CandidateRouteService service =
            new CandidateRouteService(port, properties(5, 10_000));

    @Test
    void nonSelectedStatusesAndEmptyCandidatesDoNotCallPort() {
        var noLocation = CandidateSelectionResult.empty(
                CandidateSelectionStatus.NO_LOCATION,
                false,
                20_000.0,
                100,
                15
        );
        var noCandidates = CandidateSelectionResult.empty(
                CandidateSelectionStatus.NO_CANDIDATES,
                true,
                20_000.0,
                100,
                15
        );

        assertThat(service.routeCandidates(
                noLocationContext(),
                noLocation
        ).candidates()).isEmpty();
        assertThat(service.routeCandidates(
                movingContext(90.0, 1.0),
                noCandidates
        ).candidates()).isEmpty();
        verifyNoInteractions(port);
    }

    @Test
    void routesOnlyFirstFiveOfSevenCandidatesWithinRadius() {
        CandidateSelectionResult selection = selection(7);
        stubSuccessfulRoutes();
        ArgumentCaptor<com.example.restplace.routing.domain.RouteOrigin>
                originCaptor = ArgumentCaptor.forClass(
                        com.example.restplace.routing.domain.RouteOrigin.class
                );
        @SuppressWarnings("unchecked")
        ArgumentCaptor<List<com.example.restplace.routing.domain.RouteDestination>>
                destinationCaptor = ArgumentCaptor.forClass(List.class);

        var result = service.routeCandidates(
                movingContext(90.0, 1.0),
                selection
        );

        verify(port, times(1)).calculateRoutes(
                originCaptor.capture(),
                destinationCaptor.capture()
        );
        assertThat(originCaptor.getValue().latitude()).isZero();
        assertThat(originCaptor.getValue().longitude()).isZero();
        assertThat(destinationCaptor.getValue())
                .extracting(destination -> destination.key())
                .containsExactly("1", "2", "3", "4", "5");
        assertThat(result.requestedCandidateCount()).isEqualTo(5);
        assertThat(result.successfulCandidateCount()).isEqualTo(5);
        assertThat(result.candidates())
                .extracting(candidate -> candidate.candidate())
                .containsExactlyElementsOf(selection.candidates().subList(0, 5));
    }

    @Test
    void filtersOutsideCandidatesBeforeApplyingDestinationLimit() {
        CandidateSelectionResult selection = selectionWithDistances(
                15_000.0,
                16_000.0,
                12_000.0,
                4_000.0,
                6_000.0,
                8_000.0
        );
        stubSuccessfulRoutes();
        @SuppressWarnings("unchecked")
        ArgumentCaptor<List<com.example.restplace.routing.domain.RouteDestination>>
                destinationCaptor = ArgumentCaptor.forClass(List.class);

        var result = service.routeCandidates(
                movingContext(90.0, 1.0),
                selection
        );

        verify(port, times(1)).calculateRoutes(
                org.mockito.ArgumentMatchers.any(),
                destinationCaptor.capture()
        );
        assertThat(destinationCaptor.getValue())
                .extracting(destination -> destination.key())
                .containsExactly("4", "5", "6");
        assertThat(result.requestedCandidateCount()).isEqualTo(3);
    }

    @Test
    void includesExactRadiusBoundaryAndExcludesOnlyGreaterDistance() {
        CandidateSelectionResult selection = selectionWithDistances(
                9_999.9,
                10_000.0,
                10_000.000_1
        );
        stubSuccessfulRoutes();
        @SuppressWarnings("unchecked")
        ArgumentCaptor<List<com.example.restplace.routing.domain.RouteDestination>>
                destinationCaptor = ArgumentCaptor.forClass(List.class);

        service.routeCandidates(movingContext(90.0, 1.0), selection);

        verify(port).calculateRoutes(
                org.mockito.ArgumentMatchers.any(),
                destinationCaptor.capture()
        );
        assertThat(destinationCaptor.getValue())
                .extracting(destination -> destination.key())
                .containsExactly("1", "2");
    }

    @Test
    void allCandidatesOutsideRadiusReturnEmptyWithoutCallingPort() {
        var result = service.routeCandidates(
                movingContext(90.0, 1.0),
                selectionWithDistances(10_000.1, 12_000.0)
        );

        assertThat(result.candidateSelectionStatus())
                .isEqualTo(CandidateSelectionStatus.SELECTED);
        assertThat(result.requestedCandidateCount()).isZero();
        assertThat(result.successfulCandidateCount()).isZero();
        assertThat(result.failedCandidateCount()).isZero();
        assertThat(result.candidates()).isEmpty();
        verifyNoInteractions(port);
    }

    @Test
    void preservesPhaseFiveOrderAfterRadiusFiltering() {
        CandidateSelectionResult selection = selectionWithDistances(
                8_000.0,
                3_000.0,
                9_000.0
        );
        stubSuccessfulRoutes();
        @SuppressWarnings("unchecked")
        ArgumentCaptor<List<com.example.restplace.routing.domain.RouteDestination>>
                destinationCaptor = ArgumentCaptor.forClass(List.class);

        service.routeCandidates(movingContext(90.0, 1.0), selection);

        verify(port).calculateRoutes(
                org.mockito.ArgumentMatchers.any(),
                destinationCaptor.capture()
        );
        assertThat(destinationCaptor.getValue())
                .extracting(destination -> destination.key())
                .containsExactly("1", "2", "3");
    }

    @Test
    void routesAllThreeWhenFewerThanConfiguredMaximum() {
        CandidateSelectionResult selection = selection(3);
        when(port.calculateRoutes(
                org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.anyList()
        )).thenReturn(new RouteBatchResult(List.of(
                RouteEstimate.success("1", 100, 10),
                RouteEstimate.success("2", 200, 20),
                RouteEstimate.success("3", 300, 30)
        )));

        var result = service.routeCandidates(
                movingContext(90.0, 1.0),
                selection
        );

        assertThat(result.requestedCandidateCount()).isEqualTo(3);
        assertThat(result.candidates()).hasSize(3);
    }

    @Test
    void combinesSuccessFailureAndMissingResultsByKey() {
        CandidateSelectionResult selection = selection(3);
        when(port.calculateRoutes(
                org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.anyList()
        )).thenReturn(new RouteBatchResult(List.of(
                RouteEstimate.noRoute("2", 104, "no route"),
                RouteEstimate.success("1", 100, 10)
        )));

        var result = service.routeCandidates(
                movingContext(90.0, 1.0),
                selection
        );

        assertThat(result.successfulCandidateCount()).isEqualTo(1);
        assertThat(result.failedCandidateCount()).isEqualTo(2);
        assertThat(result.candidates())
                .extracting(candidate -> candidate.route().destinationKey())
                .containsExactly("1", "2", "3");
        assertThat(result.candidates().getFirst().candidate())
                .isSameAs(selection.candidates().getFirst());
    }

    @Test
    void returnedCandidatesAreImmutable() {
        when(port.calculateRoutes(
                org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.anyList()
        )).thenReturn(new RouteBatchResult(List.of(
                RouteEstimate.success("1", 100, 10)
        )));

        var result = service.routeCandidates(
                movingContext(90.0, 1.0),
                selection(1)
        );

        assertThatThrownBy(() -> result.candidates().clear())
                .isInstanceOf(UnsupportedOperationException.class);
    }

    private CandidateSelectionResult selection(int count) {
        List<PreRoutingPlaceCandidate> candidates =
                LongStream.rangeClosed(1, count)
                        .mapToObj(this::candidate)
                        .toList();
        return selection(candidates);
    }

    private CandidateSelectionResult selectionWithDistances(
            double... distances
    ) {
        List<PreRoutingPlaceCandidate> candidates = new ArrayList<>();
        for (int index = 0; index < distances.length; index++) {
            candidates.add(candidate(index + 1L, distances[index]));
        }
        return selection(candidates);
    }

    private CandidateSelectionResult selection(
            List<PreRoutingPlaceCandidate> candidates
    ) {
        int count = candidates.size();
        return new CandidateSelectionResult(
                CandidateSelectionStatus.SELECTED,
                false,
                false,
                0,
                20_000.0,
                100,
                15,
                count,
                count,
                candidates
        );
    }

    private PreRoutingPlaceCandidate candidate(long id) {
        return candidate(id, id * 100.0);
    }

    private PreRoutingPlaceCandidate candidate(long id, double distanceMeters) {
        return new PreRoutingPlaceCandidate(
                place(
                        id,
                        com.example.restplace.place.domain.PlaceCategory
                                .REST_AREA,
                        37.0 + id * 0.001,
                        127.0 + id * 0.001,
                        distanceMeters
                ),
                null,
                null,
                DirectionBand.UNKNOWN,
                null,
                false,
                45.0,
                30.0,
                0.0,
                75.0
        );
    }

    private void stubSuccessfulRoutes() {
        when(port.calculateRoutes(
                org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.anyList()
        )).thenAnswer(invocation -> {
            List<com.example.restplace.routing.domain.RouteDestination>
                    destinations = invocation.getArgument(1);
            return new RouteBatchResult(destinations.stream()
                    .map(destination -> RouteEstimate.success(
                            destination.key(),
                            1_000,
                            100
                    ))
                    .toList());
        });
    }

    private KakaoMobilityRoutingProperties properties(
            int maxDestinations,
            int radiusMeters
    ) {
        return new KakaoMobilityRoutingProperties(
                URI.create("https://example.test"),
                "test-api-key",
                Duration.ofSeconds(1),
                Duration.ofSeconds(1),
                maxDestinations,
                radiusMeters,
                KakaoRoutingPriority.TIME
        );
    }
}
