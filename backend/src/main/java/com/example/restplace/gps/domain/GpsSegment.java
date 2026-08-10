package com.example.restplace.gps.domain;

public record GpsSegment(
        GpsLocation previous,
        GpsLocation current,
        double distanceMeters,
        double elapsedSeconds,
        double speedMetersPerSecond
) {

    public double speedKilometersPerHour() {
        return speedMetersPerSecond * 3.6;
    }
}
