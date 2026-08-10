package com.example.restplace.routing.domain;

import java.util.Objects;

public record RouteEstimate(
        String destinationKey,
        RouteEstimateStatus status,
        Long roadDistanceMeters,
        Long durationSeconds,
        Integer providerResultCode,
        String failureReason
) {

    public RouteEstimate {
        if (destinationKey == null || destinationKey.isBlank()) {
            throw new IllegalArgumentException(
                    "destinationKey must not be blank."
            );
        }
        destinationKey = destinationKey.trim();
        Objects.requireNonNull(status, "status must not be null.");

        if (status == RouteEstimateStatus.SUCCESS) {
            requireNonNegative(roadDistanceMeters, "roadDistanceMeters");
            requireNonNegative(durationSeconds, "durationSeconds");
            if (failureReason != null) {
                throw new IllegalArgumentException(
                        "successful route must not have a failure reason."
                );
            }
        } else {
            if (roadDistanceMeters != null || durationSeconds != null) {
                throw new IllegalArgumentException(
                        "failed route must not have distance or duration."
                );
            }
            if (failureReason == null || failureReason.isBlank()) {
                throw new IllegalArgumentException(
                        "failed route requires a failure reason."
                );
            }
            failureReason = failureReason.trim();
        }
    }

    public static RouteEstimate success(
            String destinationKey,
            long roadDistanceMeters,
            long durationSeconds
    ) {
        return new RouteEstimate(
                destinationKey,
                RouteEstimateStatus.SUCCESS,
                roadDistanceMeters,
                durationSeconds,
                0,
                null
        );
    }

    public static RouteEstimate noRoute(
            String destinationKey,
            int providerResultCode,
            String failureReason
    ) {
        return new RouteEstimate(
                destinationKey,
                RouteEstimateStatus.NO_ROUTE,
                null,
                null,
                providerResultCode,
                failureReason
        );
    }

    public static RouteEstimate failed(
            String destinationKey,
            Integer providerResultCode,
            String failureReason
    ) {
        return new RouteEstimate(
                destinationKey,
                RouteEstimateStatus.FAILED,
                null,
                null,
                providerResultCode,
                failureReason
        );
    }

    public boolean successful() {
        return status == RouteEstimateStatus.SUCCESS;
    }

    private static void requireNonNegative(Long value, String fieldName) {
        if (value == null || value < 0L) {
            throw new IllegalArgumentException(
                    fieldName + " must be non-negative."
            );
        }
    }
}
