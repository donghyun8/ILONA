package com.example.restplace.routing.domain;

public record RouteDestination(
        String key,
        double latitude,
        double longitude
) {

    public RouteDestination {
        if (key == null || key.isBlank()) {
            throw new IllegalArgumentException(
                    "destination key must not be blank."
            );
        }
        key = key.trim();
        RouteOrigin.validateLatitude(latitude);
        RouteOrigin.validateLongitude(longitude);
    }
}
