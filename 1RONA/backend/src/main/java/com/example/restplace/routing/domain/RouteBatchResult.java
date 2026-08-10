package com.example.restplace.routing.domain;

import java.util.HashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;

public record RouteBatchResult(
        List<RouteEstimate> estimates
) {

    public RouteBatchResult {
        estimates = List.copyOf(
                Objects.requireNonNull(estimates, "estimates must not be null.")
        );
        Set<String> keys = new HashSet<>();
        for (RouteEstimate estimate : estimates) {
            Objects.requireNonNull(estimate, "estimate must not be null.");
            if (!keys.add(estimate.destinationKey())) {
                throw new IllegalArgumentException(
                        "route estimate keys must be unique."
                );
            }
        }
    }
}
