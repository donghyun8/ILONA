package com.example.restplace.gps.calculator;

import com.example.restplace.gps.config.GpsProperties;
import com.example.restplace.gps.domain.GpsLocation;
import com.example.restplace.gps.domain.GpsSegment;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.util.Optional;

@Component
public class GpsSegmentCalculator {

    private static final double NANOS_PER_SECOND = 1_000_000_000.0;

    private final HaversineDistanceCalculator distanceCalculator;
    private final GpsProperties properties;

    public GpsSegmentCalculator(
            HaversineDistanceCalculator distanceCalculator,
            GpsProperties properties
    ) {
        this.distanceCalculator = distanceCalculator;
        this.properties = properties;
    }

    public Optional<GpsSegment> calculate(GpsLocation previous, GpsLocation current) {
        Duration elapsed = Duration.between(previous.recordedAt(), current.recordedAt());
        if (elapsed.isZero()
                || elapsed.isNegative()
                || elapsed.compareTo(properties.maxSegmentDuration()) > 0) {
            return Optional.empty();
        }

        double elapsedSeconds = elapsed.toNanos() / NANOS_PER_SECOND;
        double distanceMeters = distanceCalculator.distanceMeters(previous, current);
        double speedMetersPerSecond = distanceMeters / elapsedSeconds;
        if (speedMetersPerSecond > properties.maxSpeedMetersPerSecond()) {
            return Optional.empty();
        }

        return Optional.of(new GpsSegment(
                previous,
                current,
                distanceMeters,
                elapsedSeconds,
                speedMetersPerSecond
        ));
    }
}
