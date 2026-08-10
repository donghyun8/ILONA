package com.example.restplace.routing.domain;

public record RouteOrigin(
        double latitude,
        double longitude
) {

    public RouteOrigin {
        validateLatitude(latitude);
        validateLongitude(longitude);
    }

    static void validateLatitude(double value) {
        if (!Double.isFinite(value) || value < -90.0 || value > 90.0) {
            throw new IllegalArgumentException(
                    "latitude must be finite and between -90 and 90."
            );
        }
    }

    static void validateLongitude(double value) {
        if (!Double.isFinite(value) || value < -180.0 || value > 180.0) {
            throw new IllegalArgumentException(
                    "longitude must be finite and between -180 and 180."
            );
        }
    }
}
