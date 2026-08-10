package com.example.restplace.routing.service;

import com.example.restplace.gps.calculator.BearingCalculator;
import com.example.restplace.gps.domain.CurrentDrivingContext;
import com.example.restplace.gps.service.DrivingStateService;
import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.place.query.NearbyPlace;
import com.example.restplace.place.service.NearbyPlaceSearchService;
import com.example.restplace.recommendation.candidate.config.CandidateSelectionProperties;
import com.example.restplace.recommendation.candidate.domain.CandidateSelectionResult;
import com.example.restplace.recommendation.candidate.policy.CandidateRankingPolicy;
import com.example.restplace.recommendation.candidate.policy.DirectionPolicy;
import com.example.restplace.recommendation.candidate.policy.PlaceTypePriorityPolicy;
import com.example.restplace.recommendation.candidate.service.CandidateSelectionService;
import com.example.restplace.recommendation.candidate.support.CandidateSelectionPropertiesTestFixture;
import com.example.restplace.routing.adapter.kakao.KakaoMobilityRoutingProperties;
import com.example.restplace.routing.adapter.kakao.KakaoRoutingPriority;
import com.example.restplace.routing.domain.RouteBatchResult;
import com.example.restplace.routing.domain.RouteEstimate;
import com.example.restplace.routing.domain.RouteEstimateStatus;
import com.example.restplace.routing.port.RouteCalculationPort;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.net.URI;
import java.time.Duration;
import java.util.List;
import java.util.stream.LongStream;

import static com.example.restplace.recommendation.candidate.support.CandidateTestData.movingContext;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.place;
import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class Phase5CandidateRoutingIntegrationTest {

    @Test
    void phase5SevenCandidatesRouteTopFiveWithFourSuccesses() {
        CurrentDrivingContext context = movingContext(90.0, 1.0);
        DrivingStateService drivingStateService =
                mock(DrivingStateService.class);
        NearbyPlaceSearchService nearbyPlaceSearchService =
                mock(NearbyPlaceSearchService.class);
        when(drivingStateService.currentContext()).thenReturn(context);
        when(nearbyPlaceSearchService.findNearby(
                org.mockito.ArgumentMatchers.any()
        )).thenReturn(sevenPlaces());
        CandidateSelectionService candidateSelectionService =
                candidateSelectionService(
                        drivingStateService,
                        nearbyPlaceSearchService
                );
        CandidateSelectionResult selection =
                candidateSelectionService.selectCandidates();

        RouteCalculationPort routeCalculationPort =
                mock(RouteCalculationPort.class);
        when(routeCalculationPort.calculateRoutes(
                org.mockito.ArgumentMatchers.any(),
                org.mockito.ArgumentMatchers.anyList()
        )).thenAnswer(invocation -> {
            List<com.example.restplace.routing.domain.RouteDestination>
                    destinations = invocation.getArgument(1);
            return new RouteBatchResult(List.of(
                    RouteEstimate.success(
                            destinations.get(0).key(),
                            1_000,
                            100
                    ),
                    RouteEstimate.success(
                            destinations.get(1).key(),
                            2_000,
                            200
                    ),
                    RouteEstimate.success(
                            destinations.get(2).key(),
                            3_000,
                            300
                    ),
                    RouteEstimate.success(
                            destinations.get(3).key(),
                            4_000,
                            400
                    ),
                    RouteEstimate.noRoute(
                            destinations.get(4).key(),
                            104,
                            "no route"
                    )
            ));
        });
        CandidateRouteService candidateRouteService =
                new CandidateRouteService(
                        routeCalculationPort,
                        routingProperties()
                );
        @SuppressWarnings("unchecked")
        ArgumentCaptor<List<com.example.restplace.routing.domain.RouteDestination>>
                destinationsCaptor = ArgumentCaptor.forClass(List.class);

        var result = candidateRouteService.routeCandidates(context, selection);

        verify(routeCalculationPort, times(1)).calculateRoutes(
                org.mockito.ArgumentMatchers.any(),
                destinationsCaptor.capture()
        );
        assertThat(selection.selectedCandidateCount()).isEqualTo(7);
        assertThat(destinationsCaptor.getValue()).hasSize(5);
        assertThat(result.requestedCandidateCount()).isEqualTo(5);
        assertThat(result.successfulCandidateCount()).isEqualTo(4);
        assertThat(result.failedCandidateCount()).isEqualTo(1);
        assertThat(result.candidates())
                .extracting(candidate -> candidate.route().status())
                .containsExactly(
                        RouteEstimateStatus.SUCCESS,
                        RouteEstimateStatus.SUCCESS,
                        RouteEstimateStatus.SUCCESS,
                        RouteEstimateStatus.SUCCESS,
                        RouteEstimateStatus.NO_ROUTE
                );
        assertThat(result.candidates())
                .extracting(candidate -> candidate.candidate())
                .containsExactlyElementsOf(selection.candidates().subList(0, 5));
    }

    private CandidateSelectionService candidateSelectionService(
            DrivingStateService drivingStateService,
            NearbyPlaceSearchService nearbyPlaceSearchService
    ) {
        CandidateSelectionProperties properties =
                CandidateSelectionPropertiesTestFixture.defaultProperties();
        DirectionPolicy directionPolicy = new DirectionPolicy(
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

    private List<NearbyPlace> sevenPlaces() {
        return LongStream.rangeClosed(1, 7)
                .mapToObj(id -> place(
                        id,
                        PlaceCategory.REST_AREA,
                        37.0,
                        127.0 + id * 0.001,
                        id * 100.0
                ))
                .toList();
    }

    private KakaoMobilityRoutingProperties routingProperties() {
        return new KakaoMobilityRoutingProperties(
                URI.create("https://example.test"),
                "test-api-key",
                Duration.ofSeconds(1),
                Duration.ofSeconds(1),
                5,
                5_000,
                KakaoRoutingPriority.TIME
        );
    }
}
