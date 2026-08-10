package com.example.restplace.gps.policy;

import com.example.restplace.gps.config.GpsProperties;
import org.springframework.stereotype.Component;

import java.time.Duration;
import java.util.List;

@Component
public class ConfidencePolicy {

    private static final double POINT_COVERAGE_WEIGHT = 0.35;
    private static final double SEGMENT_VALIDITY_WEIGHT = 0.30;
    private static final double FRESHNESS_WEIGHT = 0.20;
    private static final double CONSISTENCY_WEIGHT = 0.15;

    private final GpsProperties properties;

    public ConfidencePolicy(GpsProperties properties) {
        this.properties = properties;
    }

    public double calculate(
            int validPointCount,
            int candidateSegmentCount,
            int usedSegmentCount,
            Duration latestPointAge,
            boolean stationary,
            double totalDistanceMeters,
            Double representativeBearingDegrees,
            List<Double> validBearingDegrees
    ) {
        double pointCoverageScore = clamp(
                (double) validPointCount / properties.minValidPoints()
        );
        double segmentValidityScore = candidateSegmentCount == 0
                ? 0.0
                : clamp((double) usedSegmentCount / candidateSegmentCount);
        double freshnessScore = clamp(
                1.0 - durationSeconds(latestPointAge)
                        / durationSeconds(properties.maxAge())
        );
        double consistencyScore = stationary
                ? stationaryConsistency(totalDistanceMeters)
                : movingConsistency(
                        representativeBearingDegrees,
                        validBearingDegrees
                );

        return clamp(
                POINT_COVERAGE_WEIGHT * pointCoverageScore
                        + SEGMENT_VALIDITY_WEIGHT * segmentValidityScore
                        + FRESHNESS_WEIGHT * freshnessScore
                        + CONSISTENCY_WEIGHT * consistencyScore
        );
    }

    private double stationaryConsistency(double totalDistanceMeters) {
        double threshold = properties.stationaryDistanceThresholdMeters();
        if (threshold == 0.0) {
            return totalDistanceMeters == 0.0 ? 1.0 : 0.0;
        }
        return clamp(1.0 - totalDistanceMeters / threshold);
    }

    private double movingConsistency(
            Double representativeBearingDegrees,
            List<Double> bearings
    ) {
        if (representativeBearingDegrees == null || bearings.isEmpty()) {
            return 0.0;
        }
        double x = bearings.stream()
                .mapToDouble(Math::toRadians)
                .map(Math::cos)
                .sum();
        double y = bearings.stream()
                .mapToDouble(Math::toRadians)
                .map(Math::sin)
                .sum();
        return clamp(Math.hypot(x, y) / bearings.size());
    }

    private double durationSeconds(Duration duration) {
        return duration.toNanos() / 1_000_000_000.0;
    }

    private double clamp(double value) {
        return Math.clamp(value, 0.0, 1.0);
    }
}
