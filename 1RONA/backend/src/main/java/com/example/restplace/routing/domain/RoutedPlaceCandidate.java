package com.example.restplace.routing.domain;

import com.example.restplace.recommendation.candidate.domain.PreRoutingPlaceCandidate;

import java.util.Objects;

public record RoutedPlaceCandidate(
        PreRoutingPlaceCandidate candidate,
        RouteEstimate route
) {

    public RoutedPlaceCandidate {
        Objects.requireNonNull(candidate, "candidate must not be null.");
        Objects.requireNonNull(route, "route must not be null.");
        String expectedKey = Long.toString(candidate.place().id());
        if (!expectedKey.equals(route.destinationKey())) {
            throw new IllegalArgumentException(
                    "candidate place id must match route destination key."
            );
        }
    }
}
