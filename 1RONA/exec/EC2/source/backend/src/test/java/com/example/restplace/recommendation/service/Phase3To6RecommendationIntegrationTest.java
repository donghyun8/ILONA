package com.example.restplace.recommendation.service;

import com.example.restplace.gps.cache.GpsLocationBuffer;
import com.example.restplace.gps.calculator.BearingCalculator;
import com.example.restplace.gps.calculator.DirectionObservationCalculator;
import com.example.restplace.gps.calculator.GpsSegmentCalculator;
import com.example.restplace.gps.calculator.HaversineDistanceCalculator;
import com.example.restplace.gps.calculator.MedianSpeedCalculator;
import com.example.restplace.gps.domain.GpsLocation;
import com.example.restplace.gps.policy.ConfidencePolicy;
import com.example.restplace.gps.policy.GpsQualityPolicy;
import com.example.restplace.gps.policy.StationaryPolicy;
import com.example.restplace.gps.service.DrivingStateService;
import com.example.restplace.gps.support.GpsPropertiesTestFixture;
import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.place.query.NearbyPlace;
import com.example.restplace.place.service.NearbyPlaceSearchService;
import com.example.restplace.recommendation.candidate.config.CandidateSelectionProperties;
import com.example.restplace.recommendation.candidate.policy.CandidateRankingPolicy;
import com.example.restplace.recommendation.candidate.policy.DirectionPolicy;
import com.example.restplace.recommendation.candidate.policy.PlaceTypePriorityPolicy;
import com.example.restplace.recommendation.candidate.service.CandidateSelectionService;
import com.example.restplace.recommendation.candidate.support.CandidateSelectionPropertiesTestFixture;
import com.example.restplace.recommendation.config.RecommendationProperties;
import com.example.restplace.recommendation.domain.RecommendationStatus;
import com.example.restplace.routing.adapter.kakao.KakaoMobilityRoutingProperties;
import com.example.restplace.routing.adapter.kakao.KakaoRoutingPriority;
import com.example.restplace.routing.domain.RouteBatchResult;
import com.example.restplace.routing.domain.RouteEstimate;
import com.example.restplace.routing.domain.RouteDestination;
import com.example.restplace.routing.port.RouteCalculationPort;
import com.example.restplace.routing.service.CandidateRouteService;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.math.BigDecimal;
import java.net.URI;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class Phase3To6RecommendationIntegrationTest {

    private static final Instant BASE_TIME =
            Instant.parse("2026-07-30T05:00:00Z");
    private static final double METERS_PER_DEGREE = 111_320.0;

    @Test
    void singleGpsSnapshotConnectsSelectionKeyMappingRoutingAndTopThreeEta() {
        GpsLocationBuffer buffer = mock(GpsLocationBuffer.class);
        when(buffer.snapshot()).thenReturn(gpsSnapshot());
        Clock clock = Clock.fixed(BASE_TIME.plusSeconds(5), ZoneOffset.UTC);
        DrivingStateService drivingStateService = drivingStateService(
                buffer,
                clock
        );

        NearbyPlaceSearchService nearbyPlaceSearchService =
                mock(NearbyPlaceSearchService.class);
        when(nearbyPlaceSearchService.findNearby(any()))
                .thenReturn(places());
        CandidateSelectionService candidateSelectionService =
                candidateSelectionService(
                        drivingStateService,
                        nearbyPlaceSearchService
                );

        RouteCalculationPort routePort = mock(RouteCalculationPort.class);
        when(routePort.calculateRoutes(any(), anyList()))
                .thenAnswer(invocation -> {
                    List<RouteDestination> destinations =
                            invocation.getArgument(1);
                    return new RouteBatchResult(List.of(
                            RouteEstimate.success(
                                    destinations.get(4).key(),
                                    5_000,
                                    500
                            ),
                            RouteEstimate.success(
                                    destinations.get(1).key(),
                                    2_000,
                                    200
                            ),
                            RouteEstimate.noRoute(
                                    destinations.get(2).key(),
                                    104,
                                    "no route"
                            ),
                            RouteEstimate.success(
                                    destinations.get(0).key(),
                                    1_000,
                                    100
                            ),
                            RouteEstimate.success(
                                    destinations.get(3).key(),
                                    4_000,
                                    400
                            )
                    ));
                });
        CandidateRouteService candidateRouteService = new CandidateRouteService(
                routePort,
                routingProperties()
        );
        DrivingRecommendationService service = new DrivingRecommendationService(
                drivingStateService,
                candidateSelectionService,
                candidateRouteService,
                new RecommendationProperties(3),
                clock
        );
        @SuppressWarnings("unchecked")
        ArgumentCaptor<List<RouteDestination>> destinationsCaptor =
                ArgumentCaptor.forClass(List.class);

        var result = service.recommend();

        verify(buffer, times(1)).snapshot();
        verify(nearbyPlaceSearchService, times(1)).findNearby(any());
        verify(routePort, times(1)).calculateRoutes(
                any(),
                destinationsCaptor.capture()
        );
        assertThat(destinationsCaptor.getValue()).hasSize(5);
        assertThat(result.status()).isEqualTo(RecommendationStatus.READY);
        assertThat(result.routingRequestedCount()).isEqualTo(5);
        assertThat(result.routingSuccessCount()).isEqualTo(4);
        assertThat(result.routingFailureCount()).isEqualTo(1);
        assertThat(result.recommendations())
                .extracting(recommendation -> recommendation.placeId())
                .containsExactly(
                        Long.parseLong(destinationsCaptor.getValue().get(0).key()),
                        Long.parseLong(destinationsCaptor.getValue().get(1).key()),
                        Long.parseLong(destinationsCaptor.getValue().get(3).key())
                );
        assertThat(result.recommendations())
                .extracting(recommendation -> recommendation.etaSeconds())
                .containsExactly(100L, 200L, 400L);
    }

    private DrivingStateService drivingStateService(
            GpsLocationBuffer buffer,
            Clock clock
    ) {
        var properties = GpsPropertiesTestFixture.defaultProperties();
        HaversineDistanceCalculator distanceCalculator =
                new HaversineDistanceCalculator();
        return new DrivingStateService(
                buffer,
                new GpsQualityPolicy(properties),
                new GpsSegmentCalculator(distanceCalculator, properties),
                new DirectionObservationCalculator(
                        distanceCalculator,
                        new BearingCalculator(),
                        properties
                ),
                new MedianSpeedCalculator(),
                new StationaryPolicy(properties),
                new ConfidencePolicy(properties),
                properties,
                clock
        );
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

    private List<GpsLocation> gpsSnapshot() {
        List<GpsLocation> points = new ArrayList<>();
        for (int index = 0; index < 5; index++) {
            points.add(new GpsLocation(
                    BigDecimal.ZERO,
                    BigDecimal.valueOf(index * 8.0 / METERS_PER_DEGREE),
                    BASE_TIME.plusSeconds(index),
                    BigDecimal.valueOf(5.0)
            ));
        }
        return points;
    }

    private List<NearbyPlace> places() {
        List<NearbyPlace> places = new ArrayList<>();
        for (long id = 1; id <= 5; id++) {
            places.add(new NearbyPlace(
                    id,
                    "KOREA_EXPRESSWAY",
                    "external-" + id,
                    "휴게소 " + id,
                    PlaceCategory.REST_AREA,
                    0.0,
                    id * 0.001,
                    null,
                    "UNKNOWN",
                    "UNKNOWN",
                    false,
                    true,
                    false,
                    true,
                    Instant.EPOCH,
                    Instant.EPOCH,
                    id * 100.0
            ));
        }
        return places;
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
