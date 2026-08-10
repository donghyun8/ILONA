package com.example.restplace.routing.adapter.kakao;

import com.example.restplace.routing.adapter.kakao.dto.KakaoMobilityRouteRequest;
import com.example.restplace.routing.adapter.kakao.dto.KakaoMobilityRouteResponse;
import com.example.restplace.routing.adapter.kakao.exception.KakaoRoutingErrorType;
import com.example.restplace.routing.adapter.kakao.exception.KakaoRoutingException;
import com.example.restplace.routing.domain.RouteBatchResult;
import com.example.restplace.routing.domain.RouteDestination;
import com.example.restplace.routing.domain.RouteEstimate;
import com.example.restplace.routing.domain.RouteOrigin;
import com.example.restplace.routing.port.RouteCalculationPort;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

@Component
public class KakaoMobilityRouteAdapter implements RouteCalculationPort {

    private final KakaoMobilityRouteClient client;
    private final KakaoMobilityRoutingProperties properties;

    public KakaoMobilityRouteAdapter(
            KakaoMobilityRouteClient client,
            KakaoMobilityRoutingProperties properties
    ) {
        this.client = client;
        this.properties = properties;
    }

    @Override
    public RouteBatchResult calculateRoutes(
            RouteOrigin origin,
            List<RouteDestination> destinations
    ) {
        Objects.requireNonNull(origin, "origin must not be null.");
        List<RouteDestination> requested = validateDestinations(destinations);
        KakaoMobilityRouteResponse response = client.calculateRoutes(
                toRequest(origin, requested)
        );
        return mapResponse(requested, response);
    }

    KakaoMobilityRouteRequest toRequest(
            RouteOrigin origin,
            List<RouteDestination> destinations
    ) {
        List<KakaoMobilityRouteRequest.Destination> kakaoDestinations =
                destinations.stream()
                        .map(destination ->
                                new KakaoMobilityRouteRequest.Destination(
                                        destination.longitude(),
                                        destination.latitude(),
                                        destination.key()
                                )
                        )
                        .toList();

        return new KakaoMobilityRouteRequest(
                new KakaoMobilityRouteRequest.Coordinate(
                        origin.longitude(),
                        origin.latitude()
                ),
                kakaoDestinations,
                properties.radiusMeters(),
                properties.priority().name()
        );
    }

    RouteBatchResult mapResponse(
            List<RouteDestination> requested,
            KakaoMobilityRouteResponse response
    ) {
        if (response == null || response.routes() == null) {
            throw malformedResponse();
        }

        Set<String> requestedKeys = requested.stream()
                .map(RouteDestination::key)
                .collect(java.util.stream.Collectors.toUnmodifiableSet());
        Map<String, RouteEstimate> estimatesByKey = new HashMap<>();

        for (KakaoMobilityRouteResponse.Route route : response.routes()) {
            if (route == null || route.key() == null || route.key().isBlank()) {
                throw malformedResponse();
            }
            if (!requestedKeys.contains(route.key())) {
                continue;
            }
            if (estimatesByKey.containsKey(route.key())) {
                throw malformedResponse();
            }
            estimatesByKey.put(route.key(), mapRoute(route));
        }

        List<RouteEstimate> estimates = new ArrayList<>(requested.size());
        for (RouteDestination destination : requested) {
            estimates.add(estimatesByKey.getOrDefault(
                    destination.key(),
                    RouteEstimate.failed(
                            destination.key(),
                            null,
                            "MISSING_ROUTE_RESULT"
                    )
            ));
        }
        return new RouteBatchResult(estimates);
    }

    private RouteEstimate mapRoute(KakaoMobilityRouteResponse.Route route) {
        if (route.resultCode() == null) {
            throw malformedResponse();
        }
        if (route.resultCode() != 0) {
            String reason = route.resultMessage() == null
                    || route.resultMessage().isBlank()
                    ? "NO_ROUTE"
                    : route.resultMessage();
            return RouteEstimate.noRoute(
                    route.key(),
                    route.resultCode(),
                    reason
            );
        }
        if (route.summary() == null) {
            return RouteEstimate.failed(
                    route.key(),
                    route.resultCode(),
                    "MISSING_SUMMARY"
            );
        }
        Long distance = route.summary().distance();
        Long duration = route.summary().duration();
        if (distance == null
                || duration == null
                || distance < 0L
                || duration < 0L) {
            return RouteEstimate.failed(
                    route.key(),
                    route.resultCode(),
                    "INVALID_SUMMARY"
            );
        }
        return RouteEstimate.success(route.key(), distance, duration);
    }

    private List<RouteDestination> validateDestinations(
            List<RouteDestination> destinations
    ) {
        List<RouteDestination> requested = List.copyOf(
                Objects.requireNonNull(
                        destinations,
                        "destinations must not be null."
                )
        );
        if (requested.isEmpty()
                || requested.size() > properties.maxDestinations()) {
            throw new IllegalArgumentException(
                    "destination count must be between 1 and "
                            + properties.maxDestinations() + "."
            );
        }
        Set<String> keys = new HashSet<>();
        for (RouteDestination destination : requested) {
            Objects.requireNonNull(
                    destination,
                    "destination must not be null."
            );
            if (!keys.add(destination.key())) {
                throw new IllegalArgumentException(
                        "destination keys must be unique."
                );
            }
        }
        return requested;
    }

    private KakaoRoutingException malformedResponse() {
        return new KakaoRoutingException(
                KakaoRoutingErrorType.MALFORMED_RESPONSE
        );
    }
}
