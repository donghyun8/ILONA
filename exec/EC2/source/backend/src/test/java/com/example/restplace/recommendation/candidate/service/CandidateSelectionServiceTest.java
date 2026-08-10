package com.example.restplace.recommendation.candidate.service;

import com.example.restplace.gps.calculator.BearingCalculator;
import com.example.restplace.gps.domain.CurrentDrivingContext;
import com.example.restplace.gps.service.DrivingStateService;
import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.place.query.NearbyPlace;
import com.example.restplace.place.query.NearbyPlaceSearchCondition;
import com.example.restplace.place.service.NearbyPlaceSearchService;
import com.example.restplace.recommendation.candidate.domain.CandidateSelectionResult;
import com.example.restplace.recommendation.candidate.domain.CandidateSelectionStatus;
import com.example.restplace.recommendation.candidate.domain.DirectionBand;
import com.example.restplace.recommendation.candidate.policy.CandidateRankingPolicy;
import com.example.restplace.recommendation.candidate.policy.DirectionPolicy;
import com.example.restplace.recommendation.candidate.policy.PlaceTypePriorityPolicy;
import com.example.restplace.recommendation.candidate.support.CandidateSelectionPropertiesTestFixture;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.stream.LongStream;

import static com.example.restplace.recommendation.candidate.support.CandidateTestData.collectingContext;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.movingContext;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.noLocationContext;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.place;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.readyWithoutBearing;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.stationaryContext;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

class CandidateSelectionServiceTest {

    private final DrivingStateService drivingStateService =
            mock(DrivingStateService.class);
    private final NearbyPlaceSearchService nearbyPlaceSearchService =
            mock(NearbyPlaceSearchService.class);
    private final CandidateSelectionService service = service();

    @Test
    void noLocationReturnsStructuredEmptyResultWithoutDatabaseSearch() {
        when(drivingStateService.currentContext())
                .thenReturn(noLocationContext());

        var result = service.selectCandidates();

        assertThat(result.status()).isEqualTo(
                CandidateSelectionStatus.NO_LOCATION
        );
        assertThat(result.originalCandidateCount()).isZero();
        assertThat(result.selectedCandidateCount()).isZero();
        assertThat(result.candidates()).isEmpty();
        assertThat(result.directionContextAvailable()).isFalse();
        assertThat(result.directionApplied()).isFalse();
        assertThat(result.directionAppliedCandidateCount()).isZero();
        verify(drivingStateService, times(1)).currentContext();
        verifyNoInteractions(nearbyPlaceSearchService);
    }

    @Test
    void collectingUsesTypeAndDistanceWithoutRemovingRearCandidate() {
        NearbyPlace rear = place(
                1,
                PlaceCategory.REST_AREA,
                0.0,
                -1.0,
                500.0
        );
        when(drivingStateService.currentContext())
                .thenReturn(collectingContext());
        when(nearbyPlaceSearchService.findNearby(
                org.mockito.ArgumentMatchers.any()
        )).thenReturn(List.of(rear));

        var result = service.selectCandidates();

        assertThat(result.status()).isEqualTo(CandidateSelectionStatus.SELECTED);
        assertThat(result.directionContextAvailable()).isFalse();
        assertThat(result.directionApplied()).isFalse();
        assertThat(result.directionAppliedCandidateCount()).isZero();
        assertThat(result.candidates()).hasSize(1);
        assertThat(result.candidates().getFirst().place()).isSameAs(rear);
        assertThat(result.candidates().getFirst().directionBand())
                .isEqualTo(DirectionBand.UNKNOWN);
        assertThat(result.candidates().getFirst().directionContribution())
                .isZero();
    }

    @Test
    void readyWithoutBearingAndStationaryBothDisableDirection() {
        NearbyPlace east = place(
                1,
                PlaceCategory.REST_AREA,
                0.0,
                1.0,
                1_000.0
        );

        assertDirectionDisabled(readyWithoutBearing(), east);
        assertDirectionDisabled(stationaryContext(), east);
    }

    @Test
    void highConfidencePrioritizesForwardAndLowConfidenceReducesDifference() {
        NearbyPlace forward = place(
                1,
                PlaceCategory.REST_AREA,
                0.0,
                1.0,
                1_000.0
        );
        NearbyPlace rear = place(
                2,
                PlaceCategory.REST_AREA,
                0.0,
                -1.0,
                1_000.0
        );
        List<NearbyPlace> places = List.of(rear, forward);

        var high = select(movingContext(90.0, 1.0), places);
        var low = select(movingContext(90.0, 0.2), places);

        assertThat(high.directionContextAvailable()).isTrue();
        assertThat(high.directionApplied()).isTrue();
        assertThat(high.directionAppliedCandidateCount())
                .isEqualTo(high.selectedCandidateCount());
        assertThat(high.candidates())
                .extracting(candidate -> candidate.place().id())
                .containsExactly(1L, 2L);
        double highGap = scoreGap(high);
        double lowGap = scoreGap(low);
        assertThat(highGap).isGreaterThan(lowGap);
        assertThat(lowGap).isPositive();
    }

    @Test
    void confidenceZeroKeepsBothDirectionsAndFallsBackToDeterministicIdOrder() {
        NearbyPlace forward = place(
                2,
                PlaceCategory.REST_AREA,
                0.0,
                1.0,
                1_000.0
        );
        NearbyPlace rear = place(
                1,
                PlaceCategory.REST_AREA,
                0.0,
                -1.0,
                1_000.0
        );

        var result = select(
                movingContext(90.0, 0.0),
                List.of(forward, rear)
        );

        assertThat(result.candidates())
                .extracting(candidate -> candidate.place().id())
                .containsExactly(1L, 2L);
        assertThat(result.candidates())
                .extracting(candidate -> candidate.directionContribution())
                .containsOnly(0.0);
    }

    @Test
    void noNearbyPlacesReturnsNoCandidates() {
        when(drivingStateService.currentContext())
                .thenReturn(collectingContext());
        when(nearbyPlaceSearchService.findNearby(
                org.mockito.ArgumentMatchers.any()
        )).thenReturn(List.of());

        var result = service.selectCandidates();

        assertThat(result.status()).isEqualTo(
                CandidateSelectionStatus.NO_CANDIDATES
        );
        assertThat(result.directionContextAvailable()).isFalse();
        assertThat(result.directionApplied()).isFalse();
        assertThat(result.directionAppliedCandidateCount()).isZero();
        assertThat(result.candidates()).isEmpty();
    }

    @Test
    void sameLocationCandidateKeepsContextAvailableWithoutApplyingDirection() {
        NearbyPlace sameLocation = place(
                1,
                PlaceCategory.REST_AREA,
                0.0,
                0.0,
                0.0
        );

        var result = select(
                movingContext(90.0, 1.0),
                List.of(sameLocation)
        );

        assertThat(result.directionContextAvailable()).isTrue();
        assertThat(result.directionApplied()).isFalse();
        assertThat(result.directionAppliedCandidateCount()).isZero();
        assertThat(result.candidates().getFirst().directionApplied()).isFalse();
    }

    @Test
    void mixedCandidatesCountOnlyThoseWithDirectionActuallyApplied() {
        NearbyPlace sameLocation = place(
                1,
                PlaceCategory.REST_AREA,
                0.0,
                0.0,
                0.0
        );
        NearbyPlace forward = place(
                2,
                PlaceCategory.REST_AREA,
                0.0,
                1.0,
                1_000.0
        );
        NearbyPlace rear = place(
                3,
                PlaceCategory.REST_AREA,
                0.0,
                -1.0,
                1_000.0
        );

        var result = select(
                movingContext(90.0, 1.0),
                List.of(sameLocation, forward, rear)
        );

        assertThat(result.directionContextAvailable()).isTrue();
        assertThat(result.selectedCandidateCount()).isEqualTo(3);
        assertThat(result.directionAppliedCandidateCount()).isEqualTo(2);
        assertThat(result.directionApplied()).isTrue();
        assertThat(result.candidates())
                .filteredOn(candidate -> candidate.directionApplied())
                .hasSize(2);
    }

    @Test
    void readsContextAndSearchesDatabaseExactlyOnceWithConfiguredLimits() {
        when(drivingStateService.currentContext())
                .thenReturn(collectingContext());
        when(nearbyPlaceSearchService.findNearby(
                org.mockito.ArgumentMatchers.any()
        )).thenReturn(List.of(place(
                1,
                PlaceCategory.REST_AREA,
                0.0,
                0.01,
                1_000.0
        )));
        ArgumentCaptor<NearbyPlaceSearchCondition> conditionCaptor =
                ArgumentCaptor.forClass(NearbyPlaceSearchCondition.class);

        service.selectCandidates();

        verify(drivingStateService, times(1)).currentContext();
        verify(nearbyPlaceSearchService, times(1))
                .findNearby(conditionCaptor.capture());
        assertThat(conditionCaptor.getValue().limit()).isEqualTo(100);
        assertThat(conditionCaptor.getValue().radiusMeters())
                .isEqualTo(20_000.0);
        assertThat(conditionCaptor.getValue().categories()).isEmpty();
    }

    @Test
    void reducesOneHundredCandidatesToFifteenAndKeepsCountsAccurate() {
        List<NearbyPlace> places = LongStream.rangeClosed(1, 100)
                .mapToObj(id -> place(
                        id,
                        PlaceCategory.REST_AREA,
                        0.0,
                        0.01,
                        id * 10.0
                ))
                .toList();

        var result = select(collectingContext(), places);

        assertThat(result.originalCandidateCount()).isEqualTo(100);
        assertThat(result.selectedCandidateCount()).isEqualTo(15);
        assertThat(result.candidates()).hasSize(15);
        assertThat(result.routingCandidateLimit()).isEqualTo(15);
    }

    @Test
    void returnsAllTenCandidatesAndPreservesOriginalPlaceProjection() {
        List<NearbyPlace> places = LongStream.rangeClosed(1, 10)
                .mapToObj(id -> place(
                        id,
                        PlaceCategory.REST_AREA,
                        0.0,
                        0.01,
                        id * 100.0
                ))
                .toList();

        var result = select(collectingContext(), places);

        assertThat(result.originalCandidateCount()).isEqualTo(10);
        assertThat(result.selectedCandidateCount()).isEqualTo(10);
        assertThat(result.candidates().getFirst().place())
                .isSameAs(places.getFirst());
    }

    @Test
    void sortingIsDeterministicForReorderedIdenticalInputs() {
        List<NearbyPlace> places = new ArrayList<>(List.of(
                place(3, PlaceCategory.REST_AREA, 0.0, 0.01, 1_000.0),
                place(1, PlaceCategory.REST_AREA, 0.0, 0.01, 1_000.0),
                place(2, PlaceCategory.REST_AREA, 0.0, 0.01, 1_000.0)
        ));
        var first = select(collectingContext(), places);
        Collections.reverse(places);
        var second = select(collectingContext(), places);

        assertThat(first.candidates())
                .extracting(candidate -> candidate.place().id())
                .containsExactly(1L, 2L, 3L);
        assertThat(second.candidates())
                .extracting(candidate -> candidate.place().id())
                .containsExactly(1L, 2L, 3L);
    }

    @Test
    void resultCandidateListIsImmutable() {
        var result = select(
                collectingContext(),
                List.of(place(
                        1,
                        PlaceCategory.REST_AREA,
                        0.0,
                        0.01,
                        1_000.0
                ))
        );

        assertThatThrownBy(() -> result.candidates().clear())
                .isInstanceOf(UnsupportedOperationException.class);
    }

    private void assertDirectionDisabled(
            CurrentDrivingContext context,
            NearbyPlace place
    ) {
        var result = select(context, List.of(place));
        assertThat(result.directionContextAvailable()).isFalse();
        assertThat(result.directionApplied()).isFalse();
        assertThat(result.directionAppliedCandidateCount()).isZero();
        assertThat(result.candidates().getFirst().directionApplied()).isFalse();
        assertThat(result.candidates().getFirst().directionContribution())
                .isZero();
    }

    private CandidateSelectionResult select(
            CurrentDrivingContext context,
            List<NearbyPlace> places
    ) {
        when(drivingStateService.currentContext()).thenReturn(context);
        when(nearbyPlaceSearchService.findNearby(
                org.mockito.ArgumentMatchers.any()
        )).thenReturn(places);
        return service.selectCandidates();
    }

    private double scoreGap(CandidateSelectionResult result) {
        return result.candidates().get(0).candidatePriorityScore()
                - result.candidates().get(1).candidatePriorityScore();
    }

    private CandidateSelectionService service() {
        var properties =
                CandidateSelectionPropertiesTestFixture.defaultProperties();
        var directionPolicy = new DirectionPolicy(
                new BearingCalculator(),
                properties
        );
        return new CandidateSelectionService(
                drivingStateService,
                nearbyPlaceSearchService,
                new CandidateRankingPolicy(
                        properties,
                        new PlaceTypePriorityPolicy(properties),
                        directionPolicy
                ),
                directionPolicy,
                properties
        );
    }
}
