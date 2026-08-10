package com.example.restplace.routing.adapter.kakao;

import com.example.restplace.routing.adapter.kakao.dto.KakaoMobilityRouteRequest;
import com.example.restplace.routing.adapter.kakao.dto.KakaoMobilityRouteResponse;
import com.example.restplace.routing.adapter.kakao.exception.KakaoRoutingException;
import com.example.restplace.routing.domain.RouteDestination;
import com.example.restplace.routing.domain.RouteEstimateStatus;
import com.example.restplace.routing.domain.RouteOrigin;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.net.URI;
import java.time.Duration;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class KakaoMobilityRouteAdapterTest {

    private final KakaoMobilityRouteClient client =
            mock(KakaoMobilityRouteClient.class);
    private final KakaoMobilityRouteAdapter adapter =
            new KakaoMobilityRouteAdapter(client, properties());

    @Test
    void mapsLongitudeToXLatitudeToYAndPlaceIdKey() {
        ArgumentCaptor<KakaoMobilityRouteRequest> requestCaptor =
                ArgumentCaptor.forClass(KakaoMobilityRouteRequest.class);
        when(client.calculateRoutes(requestCaptor.capture())).thenReturn(
                response(route("123", 0, 1_500L, 240L))
        );

        var result = adapter.calculateRoutes(
                new RouteOrigin(37.1, 127.1),
                List.of(new RouteDestination("123", 37.2, 127.2))
        );

        KakaoMobilityRouteRequest request = requestCaptor.getValue();
        assertThat(request.origin().x()).isEqualTo(127.1);
        assertThat(request.origin().y()).isEqualTo(37.1);
        assertThat(request.destinations().getFirst().x()).isEqualTo(127.2);
        assertThat(request.destinations().getFirst().y()).isEqualTo(37.2);
        assertThat(request.destinations().getFirst().key()).isEqualTo("123");
        assertThat(request.radius()).isEqualTo(10_000);
        assertThat(request.priority()).isEqualTo("TIME");
        assertThat(result.estimates().getFirst().roadDistanceMeters())
                .isEqualTo(1_500L);
        assertThat(result.estimates().getFirst().durationSeconds())
                .isEqualTo(240L);
    }

    @Test
    void mapsReorderedResponseByKeyAndPreservesPartialFailure() {
        List<RouteDestination> destinations = List.of(
                new RouteDestination("1", 37.1, 127.1),
                new RouteDestination("2", 37.2, 127.2),
                new RouteDestination("3", 37.3, 127.3)
        );
        when(client.calculateRoutes(
                org.mockito.ArgumentMatchers.any()
        )).thenReturn(response(
                route("3", 0, 300L, 30L),
                route("2", 104, null, null),
                route("1", 0, 100L, 10L)
        ));

        var estimates = adapter.calculateRoutes(
                new RouteOrigin(37.0, 127.0),
                destinations
        ).estimates();

        assertThat(estimates)
                .extracting(estimate -> estimate.destinationKey())
                .containsExactly("1", "2", "3");
        assertThat(estimates)
                .extracting(estimate -> estimate.status())
                .containsExactly(
                        RouteEstimateStatus.SUCCESS,
                        RouteEstimateStatus.NO_ROUTE,
                        RouteEstimateStatus.SUCCESS
                );
    }

    @Test
    void ignoresUnknownKeyAndMarksMissingRequestedKeyFailed() {
        when(client.calculateRoutes(
                org.mockito.ArgumentMatchers.any()
        )).thenReturn(response(
                route("unknown", 0, 1L, 1L),
                route("1", 0, 100L, 10L)
        ));

        var estimates = adapter.calculateRoutes(
                new RouteOrigin(37.0, 127.0),
                List.of(
                        new RouteDestination("1", 37.1, 127.1),
                        new RouteDestination("2", 37.2, 127.2)
                )
        ).estimates();

        assertThat(estimates.get(0).status())
                .isEqualTo(RouteEstimateStatus.SUCCESS);
        assertThat(estimates.get(1).status())
                .isEqualTo(RouteEstimateStatus.FAILED);
        assertThat(estimates.get(1).failureReason())
                .isEqualTo("MISSING_ROUTE_RESULT");
    }

    @Test
    void missingOrInvalidSummaryFailsOnlyAffectedDestination() {
        when(client.calculateRoutes(
                org.mockito.ArgumentMatchers.any()
        )).thenReturn(response(
                new KakaoMobilityRouteResponse.Route(
                        0,
                        "success",
                        "1",
                        null
                ),
                route("2", 0, -1L, 10L),
                route("3", 0, 300L, 30L)
        ));

        var estimates = adapter.calculateRoutes(
                new RouteOrigin(37.0, 127.0),
                List.of(
                        new RouteDestination("1", 37.1, 127.1),
                        new RouteDestination("2", 37.2, 127.2),
                        new RouteDestination("3", 37.3, 127.3)
                )
        ).estimates();

        assertThat(estimates)
                .extracting(estimate -> estimate.status())
                .containsExactly(
                        RouteEstimateStatus.FAILED,
                        RouteEstimateStatus.FAILED,
                        RouteEstimateStatus.SUCCESS
                );
    }

    @Test
    void rejectsDuplicateDestinationAndResponseKeys() {
        RouteDestination duplicate =
                new RouteDestination("1", 37.1, 127.1);

        assertThatThrownBy(() -> adapter.calculateRoutes(
                new RouteOrigin(37.0, 127.0),
                List.of(duplicate, duplicate)
        )).isInstanceOf(IllegalArgumentException.class);

        when(client.calculateRoutes(
                org.mockito.ArgumentMatchers.any()
        )).thenReturn(response(
                route("1", 0, 100L, 10L),
                route("1", 0, 200L, 20L)
        ));
        assertThatThrownBy(() -> adapter.calculateRoutes(
                new RouteOrigin(37.0, 127.0),
                List.of(duplicate)
        )).isInstanceOf(KakaoRoutingException.class);
    }

    @Test
    void rejectsMoreThanFiveDestinationsWithoutCallingClient() {
        List<RouteDestination> destinations =
                java.util.stream.IntStream.rangeClosed(1, 6)
                        .mapToObj(id -> new RouteDestination(
                                Integer.toString(id),
                                37.0,
                                127.0
                        ))
                        .toList();

        assertThatThrownBy(() -> adapter.calculateRoutes(
                new RouteOrigin(37.0, 127.0),
                destinations
        )).isInstanceOf(IllegalArgumentException.class);
    }

    private KakaoMobilityRoutingProperties properties() {
        return new KakaoMobilityRoutingProperties(
                URI.create("https://example.test"),
                "test-api-key",
                Duration.ofSeconds(1),
                Duration.ofSeconds(1),
                5,
                10_000,
                KakaoRoutingPriority.TIME
        );
    }

    private KakaoMobilityRouteResponse response(
            KakaoMobilityRouteResponse.Route... routes
    ) {
        return new KakaoMobilityRouteResponse(
                "transaction",
                List.of(routes)
        );
    }

    private KakaoMobilityRouteResponse.Route route(
            String key,
            int resultCode,
            Long distance,
            Long duration
    ) {
        return new KakaoMobilityRouteResponse.Route(
                resultCode,
                resultCode == 0 ? "success" : "no route",
                key,
                distance == null && duration == null
                        ? null
                        : new KakaoMobilityRouteResponse.Summary(
                                distance,
                                duration
                        )
        );
    }
}
