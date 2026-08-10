package com.example.restplace.gps.policy;

import com.example.restplace.gps.config.GpsProperties;
import org.springframework.stereotype.Component;

@Component
public class StationaryPolicy {

    private final GpsProperties properties;

    public StationaryPolicy(GpsProperties properties) {
        this.properties = properties;
    }

    public boolean isStationary(
            double representativeSpeedMetersPerSecond,
            double totalDistanceMeters,
            double observationSeconds,
            int validPointCount
    ) {
        return validPointCount >= properties.minValidPoints()
                && observationSeconds >= durationSeconds(
                        properties.minObservationDuration()
                )
                && representativeSpeedMetersPerSecond
                < properties.stationarySpeedThresholdMetersPerSecond()
                && totalDistanceMeters < properties.stationaryDistanceThresholdMeters();
    }

    private double durationSeconds(java.time.Duration duration) {
        return duration.toNanos() / 1_000_000_000.0;
    }
}
