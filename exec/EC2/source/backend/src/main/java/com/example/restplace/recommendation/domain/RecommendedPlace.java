package com.example.restplace.recommendation.domain;

import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.recommendation.candidate.domain.DirectionBand;

import java.util.List;
import java.util.Objects;

public record RecommendedPlace(
        int rank,
        long placeId,
        String name,
        PlaceCategory category,
        String source,
        double latitude,
        double longitude,
        double straightDistanceMeters,
        long roadDistanceMeters,
        long etaSeconds,
        long etaMinutes,
        DirectionBand directionBand,
        List<String> reasons
) {

    public RecommendedPlace {
        if (rank < 1) {
            throw new IllegalArgumentException("rank must be positive.");
        }
        Objects.requireNonNull(name, "name must not be null.");
        Objects.requireNonNull(category, "category must not be null.");
        Objects.requireNonNull(source, "source must not be null.");
        Objects.requireNonNull(
                directionBand,
                "directionBand must not be null."
        );
        reasons = List.copyOf(
                Objects.requireNonNull(reasons, "reasons must not be null.")
        );
        if (!Double.isFinite(latitude)
                || !Double.isFinite(longitude)
                || !Double.isFinite(straightDistanceMeters)
                || straightDistanceMeters < 0.0
                || roadDistanceMeters < 0L
                || etaSeconds < 0L
                || etaMinutes < 0L) {
            throw new IllegalArgumentException(
                    "recommendation distances, coordinates and ETA must be valid."
            );
        }
        if (reasons.isEmpty() || reasons.size() > 3) {
            throw new IllegalArgumentException(
                    "recommendation requires between one and three reasons."
            );
        }
    }
}
