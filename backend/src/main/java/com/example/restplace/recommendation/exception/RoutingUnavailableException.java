package com.example.restplace.recommendation.exception;

import java.util.Objects;

public class RoutingUnavailableException extends RuntimeException {

    private final RoutingFailureType failureType;

    public RoutingUnavailableException(RoutingFailureType failureType) {
        super("Routing service is unavailable.");
        this.failureType = Objects.requireNonNull(
                failureType,
                "failureType must not be null."
        );
    }

    public RoutingFailureType failureType() {
        return failureType;
    }
}
