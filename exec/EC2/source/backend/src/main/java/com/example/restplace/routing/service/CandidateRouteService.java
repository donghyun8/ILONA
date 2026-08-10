package com.example.restplace.routing.service;

import com.example.restplace.gps.domain.CurrentDrivingContext;
import com.example.restplace.recommendation.candidate.domain.CandidateSelectionResult;
import com.example.restplace.recommendation.candidate.domain.CandidateSelectionStatus;
import com.example.restplace.recommendation.candidate.domain.PreRoutingPlaceCandidate;
import com.example.restplace.routing.adapter.kakao.KakaoMobilityRoutingProperties;
import com.example.restplace.routing.domain.RouteBatchResult;
import com.example.restplace.routing.domain.RouteDestination;
import com.example.restplace.routing.domain.RouteEstimate;
import com.example.restplace.routing.domain.RouteOrigin;
import com.example.restplace.routing.domain.RoutedCandidateResult;
import com.example.restplace.routing.domain.RoutedPlaceCandidate;
import com.example.restplace.routing.port.RouteCalculationPort;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.function.Function;
import java.util.stream.Collectors;

@Service
public class CandidateRouteService {

    private final RouteCalculationPort routeCalculationPort;
    private final KakaoMobilityRoutingProperties properties;

    public CandidateRouteService(
            RouteCalculationPort routeCalculationPort,
            KakaoMobilityRoutingProperties properties
    ) {
        this.routeCalculationPort = routeCalculationPort;
        this.properties = properties;
    }

    public RoutedCandidateResult routeCandidates(
            CurrentDrivingContext context,
            CandidateSelectionResult selection
    ) {
        Objects.requireNonNull(context, "context must not be null.");
        Objects.requireNonNull(selection, "selection must not be null.");
        if (selection.status() != CandidateSelectionStatus.SELECTED
                || selection.candidates().isEmpty()) {
            return RoutedCandidateResult.empty(selection.status());
        }
        if (!context.hasLocation()) {
            throw new IllegalArgumentException(
                    "selected candidates require a current location."
            );
        }

        List<PreRoutingPlaceCandidate> candidates = selection.candidates()
                .stream()
                .filter(candidate ->
                        candidate.straightDistanceMeters()
                                <= properties.radiusMeters()
                )
                .limit(properties.maxDestinations())
                .toList();
        if (candidates.isEmpty()) {
            return RoutedCandidateResult.empty(selection.status());
        }
        List<RouteDestination> destinations = candidates.stream()
                .map(this::toDestination)
                .toList();
        RouteBatchResult batchResult = Objects.requireNonNull(
                routeCalculationPort.calculateRoutes(
                        new RouteOrigin(
                                context.latitude().doubleValue(),
                                context.longitude().doubleValue()
                        ),
                        destinations
                ),
                "route batch result must not be null."
        );

        Map<String, RouteEstimate> estimatesByKey =
                batchResult.estimates().stream()
                        .collect(Collectors.toUnmodifiableMap(
                                RouteEstimate::destinationKey,
                                Function.identity()
                        ));
        List<RoutedPlaceCandidate> routedCandidates = candidates.stream()
                .map(candidate -> new RoutedPlaceCandidate(
                        candidate,
                        estimatesByKey.getOrDefault(
                                Long.toString(candidate.place().id()),
                                RouteEstimate.failed(
                                        Long.toString(candidate.place().id()),
                                        null,
                                        "MISSING_ROUTE_RESULT"
                                )
                        )
                ))
                .toList();
        int successCount = Math.toIntExact(
                routedCandidates.stream()
                        .filter(candidate -> candidate.route().successful())
                        .count()
        );

        return new RoutedCandidateResult(
                selection.status(),
                routedCandidates.size(),
                successCount,
                routedCandidates.size() - successCount,
                routedCandidates
        );
    }

    private RouteDestination toDestination(
            PreRoutingPlaceCandidate candidate
    ) {
        return new RouteDestination(
                Long.toString(candidate.place().id()),
                candidate.place().latitude(),
                candidate.place().longitude()
        );
    }
}
