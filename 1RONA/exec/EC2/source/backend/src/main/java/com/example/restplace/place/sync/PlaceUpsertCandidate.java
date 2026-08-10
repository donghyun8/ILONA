package com.example.restplace.place.sync;

import com.example.restplace.place.domain.PlaceCategory;

public record PlaceUpsertCandidate(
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
        boolean driveThroughAvailable
) {
}
