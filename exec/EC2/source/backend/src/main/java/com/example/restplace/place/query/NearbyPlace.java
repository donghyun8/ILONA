package com.example.restplace.place.query;

import com.example.restplace.place.domain.PlaceCategory;

import java.time.Instant;

public record NearbyPlace(
        long id,
        String source,
        String externalPlaceId,
        String name,
        PlaceCategory category,
        double latitude,
        double longitude,
        String highwayRouteNo,
        String highwayDirection,
        String roadSideHint,
        boolean open24Hours,
        boolean parkingAvailable,
        boolean driveThroughAvailable,
        boolean active,
        Instant createdAt,
        Instant updatedAt,
        double distanceMeters
) {

    public NearbyPlace {
        if (!Double.isFinite(distanceMeters) || distanceMeters < 0.0) {
            throw new IllegalArgumentException(
                    "distanceMeters must be finite and non-negative."
            );
        }
    }
}
