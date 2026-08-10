package com.example.restplace.place.domain;

import java.time.Instant;

public record Place(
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
        Instant updatedAt
) {
}
