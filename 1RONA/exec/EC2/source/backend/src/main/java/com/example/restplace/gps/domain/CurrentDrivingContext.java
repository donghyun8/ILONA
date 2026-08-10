package com.example.restplace.gps.domain;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.Objects;

public record CurrentDrivingContext(
        GpsLocation latestValidLocation,
        DrivingState drivingState
) {

    public CurrentDrivingContext {
        Objects.requireNonNull(drivingState, "drivingState must not be null.");
    }

    public boolean hasLocation() {
        return latestValidLocation != null;
    }

    public BigDecimal latitude() {
        return hasLocation() ? latestValidLocation.latitude() : null;
    }

    public BigDecimal longitude() {
        return hasLocation() ? latestValidLocation.longitude() : null;
    }

    public DrivingStateStatus state() {
        return drivingState.state();
    }

    public Double bearingDegrees() {
        return drivingState.bearingDegrees();
    }

    public Boolean stationary() {
        return drivingState.stationary();
    }

    public Double confidence() {
        return drivingState.confidence();
    }

    public Instant latestRecordedAt() {
        return hasLocation() ? latestValidLocation.recordedAt() : null;
    }
}
