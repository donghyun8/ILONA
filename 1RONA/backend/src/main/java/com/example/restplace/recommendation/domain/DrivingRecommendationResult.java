package com.example.restplace.recommendation.domain;

import java.time.Instant;
import java.util.List;
import java.util.Objects;

public record DrivingRecommendationResult(
        RecommendationStatus status,
        Instant generatedAt,
        boolean directionContextAvailable,
        boolean directionApplied,
        int searchedCandidateCount,
        int preRoutingCandidateCount,
        int routingRequestedCount,
        int routingSuccessCount,
        int routingFailureCount,
        List<RecommendedPlace> recommendations
) {

    public DrivingRecommendationResult {
        Objects.requireNonNull(status, "status must not be null.");
        Objects.requireNonNull(generatedAt, "generatedAt must not be null.");
        recommendations = List.copyOf(
                Objects.requireNonNull(
                        recommendations,
                        "recommendations must not be null."
                )
        );
        if (searchedCandidateCount < 0
                || preRoutingCandidateCount < 0
                || routingRequestedCount < 0
                || routingSuccessCount < 0
                || routingFailureCount < 0) {
            throw new IllegalArgumentException(
                    "recommendation counts must be non-negative."
            );
        }
        if (routingSuccessCount + routingFailureCount
                != routingRequestedCount) {
            throw new IllegalArgumentException(
                    "routing counts must add up to requested count."
            );
        }
        if (recommendations.size() > routingSuccessCount
                || recommendations.size() > 3) {
            throw new IllegalArgumentException(
                    "recommendations must not exceed successful routes or three."
            );
        }
        if ((status == RecommendationStatus.READY)
                != !recommendations.isEmpty()) {
            throw new IllegalArgumentException(
                    "READY status must match a non-empty recommendation list."
            );
        }
    }
}
