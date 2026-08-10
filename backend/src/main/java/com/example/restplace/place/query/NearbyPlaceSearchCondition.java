package com.example.restplace.place.query;

import com.example.restplace.place.domain.PlaceCategory;

import java.util.List;
import java.util.Objects;

public record NearbyPlaceSearchCondition(
        double latitude,
        double longitude,
        double radiusMeters,
        int limit,
        List<PlaceCategory> categories
) {

    public static final int MAX_LIMIT = 100;
    public static final double MAX_RADIUS_METERS = 100_000.0;

    public NearbyPlaceSearchCondition {
        requireFinite(latitude, "latitude");
        requireFinite(longitude, "longitude");
        requireFinite(radiusMeters, "radiusMeters");
        if (latitude < -90.0 || latitude > 90.0) {
            throw new IllegalArgumentException(
                    "latitude must be between -90 and 90."
            );
        }
        if (longitude < -180.0 || longitude > 180.0) {
            throw new IllegalArgumentException(
                    "longitude must be between -180 and 180."
            );
        }
        if (radiusMeters <= 0.0 || radiusMeters > MAX_RADIUS_METERS) {
            throw new IllegalArgumentException(
                    "radiusMeters must be greater than 0 and at most "
                            + MAX_RADIUS_METERS + "."
            );
        }
        if (limit < 1 || limit > MAX_LIMIT) {
            throw new IllegalArgumentException(
                    "limit must be between 1 and " + MAX_LIMIT + "."
            );
        }
        if (categories == null) {
            categories = List.of();
        } else {
            if (categories.stream().anyMatch(Objects::isNull)) {
                throw new IllegalArgumentException(
                        "categories must not contain null."
                );
            }
            categories = categories.stream().distinct().toList();
        }
    }

    public boolean hasCategoryFilter() {
        return !categories.isEmpty();
    }

    private static void requireFinite(double value, String fieldName) {
        if (!Double.isFinite(value)) {
            throw new IllegalArgumentException(fieldName + " must be finite.");
        }
    }
}
