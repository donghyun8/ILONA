package com.example.restplace.gps.service;

import com.example.restplace.gps.cache.GpsLocationBuffer;
import com.example.restplace.gps.calculator.DirectionObservationCalculator;
import com.example.restplace.gps.calculator.GpsSegmentCalculator;
import com.example.restplace.gps.calculator.MedianSpeedCalculator;
import com.example.restplace.gps.config.GpsProperties;
import com.example.restplace.gps.domain.CurrentDrivingContext;
import com.example.restplace.gps.domain.DrivingState;
import com.example.restplace.gps.domain.DrivingStateUnavailableReason;
import com.example.restplace.gps.domain.GpsLocation;
import com.example.restplace.gps.domain.GpsSegment;
import com.example.restplace.gps.policy.ConfidencePolicy;
import com.example.restplace.gps.policy.GpsQualityPolicy;
import com.example.restplace.gps.policy.StationaryPolicy;
import org.springframework.stereotype.Service;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;

@Service
public class DrivingStateService {

    private static final double NANOS_PER_SECOND = 1_000_000_000.0;

    private final GpsLocationBuffer buffer;
    private final GpsQualityPolicy qualityPolicy;
    private final GpsSegmentCalculator segmentCalculator;
    private final DirectionObservationCalculator directionObservationCalculator;
    private final MedianSpeedCalculator medianSpeedCalculator;
    private final StationaryPolicy stationaryPolicy;
    private final ConfidencePolicy confidencePolicy;
    private final GpsProperties properties;
    private final Clock clock;

    public DrivingStateService(
            GpsLocationBuffer buffer,
            GpsQualityPolicy qualityPolicy,
            GpsSegmentCalculator segmentCalculator,
            DirectionObservationCalculator directionObservationCalculator,
            MedianSpeedCalculator medianSpeedCalculator,
            StationaryPolicy stationaryPolicy,
            ConfidencePolicy confidencePolicy,
            GpsProperties properties,
            Clock clock
    ) {
        this.buffer = buffer;
        this.qualityPolicy = qualityPolicy;
        this.segmentCalculator = segmentCalculator;
        this.directionObservationCalculator = directionObservationCalculator;
        this.medianSpeedCalculator = medianSpeedCalculator;
        this.stationaryPolicy = stationaryPolicy;
        this.confidencePolicy = confidencePolicy;
        this.properties = properties;
        this.clock = clock;
    }

    public DrivingState currentState() {
        return currentContext().drivingState();
    }

    public CurrentDrivingContext currentContext() {
        List<GpsLocation> snapshot = buffer.snapshot();
        GpsLocation latestValidLocation = snapshot.stream()
                .filter(qualityPolicy::isUsable)
                .max(Comparator.comparing(GpsLocation::recordedAt))
                .orElse(null);
        return new CurrentDrivingContext(
                latestValidLocation,
                calculateState(snapshot)
        );
    }

    private DrivingState calculateState(List<GpsLocation> snapshot) {
        int observedPointCount = snapshot.size();
        int candidateSegmentCount = Math.max(0, observedPointCount - 1);
        Instant latestRecordedAt = snapshot.stream()
                .map(GpsLocation::recordedAt)
                .max(Comparator.naturalOrder())
                .orElse(null);

        boolean[] usablePoint = new boolean[observedPointCount];
        int validPointCount = 0;
        Instant earliestValidAt = null;
        Instant latestValidAt = null;
        for (int index = 0; index < observedPointCount; index++) {
            GpsLocation point = snapshot.get(index);
            usablePoint[index] = qualityPolicy.isUsable(point);
            if (usablePoint[index]) {
                validPointCount++;
                earliestValidAt = earlier(earliestValidAt, point.recordedAt());
                latestValidAt = later(latestValidAt, point.recordedAt());
            }
        }

        double observationSeconds = observationSeconds(earliestValidAt, latestValidAt);
        List<GpsSegment> validSegments = new ArrayList<>();
        boolean[] usedPoint = new boolean[observedPointCount];
        boolean[] validAdjacentSegments = new boolean[candidateSegmentCount];
        for (int index = 1; index < observedPointCount; index++) {
            if (!usablePoint[index - 1] || !usablePoint[index]) {
                continue;
            }
            var segment = segmentCalculator.calculate(
                    snapshot.get(index - 1),
                    snapshot.get(index)
            );
            if (segment.isPresent()) {
                validSegments.add(segment.get());
                usedPoint[index - 1] = true;
                usedPoint[index] = true;
                validAdjacentSegments[index - 1] = true;
            }
        }

        int usedPointCount = countTrue(usedPoint);
        int usedSegmentCount = validSegments.size();
        DrivingState.Counts counts = new DrivingState.Counts(
                observedPointCount,
                validPointCount,
                properties.minValidPoints(),
                usedPointCount,
                observedPointCount - usedPointCount,
                candidateSegmentCount,
                usedSegmentCount,
                candidateSegmentCount - usedSegmentCount
        );
        double requiredObservationSeconds = durationSeconds(
                properties.minObservationDuration()
        );

        DrivingStateUnavailableReason collectingReason = collectingReason(
                observedPointCount,
                validPointCount,
                observationSeconds,
                validSegments
        );
        if (collectingReason != null) {
            return DrivingState.collecting(
                    collectingReason,
                    counts,
                    observationSeconds,
                    requiredObservationSeconds,
                    latestRecordedAt
            );
        }

        var medianSpeed = medianSpeedCalculator.medianMetersPerSecond(validSegments);
        if (medianSpeed.isEmpty()) {
            return DrivingState.collecting(
                    DrivingStateUnavailableReason.NO_VALID_SEGMENTS,
                    counts,
                    observationSeconds,
                    requiredObservationSeconds,
                    latestRecordedAt
            );
        }
        double representativeSpeedMetersPerSecond = medianSpeed.getAsDouble();
        double totalDistanceMeters = validSegments.stream()
                .mapToDouble(GpsSegment::distanceMeters)
                .sum();
        boolean stationary = stationaryPolicy.isStationary(
                representativeSpeedMetersPerSecond,
                totalDistanceMeters,
                observationSeconds,
                validPointCount
        );
        var directionObservation = directionObservationCalculator.calculate(
                snapshot,
                validAdjacentSegments
        );
        Double bearingDegrees = stationary
                ? null
                : directionObservation.representativeBearingDegrees();
        double confidence = confidencePolicy.calculate(
                validPointCount,
                candidateSegmentCount,
                usedSegmentCount,
                latestPointAge(latestValidAt),
                stationary,
                totalDistanceMeters,
                bearingDegrees,
                directionObservation.bearingSamplesDegrees()
        );

        return DrivingState.ready(
                representativeSpeedMetersPerSecond,
                bearingDegrees,
                stationary,
                confidence,
                counts,
                observationSeconds,
                requiredObservationSeconds,
                latestRecordedAt
        );
    }

    private DrivingStateUnavailableReason collectingReason(
            int observedPointCount,
            int validPointCount,
            double observationSeconds,
            List<GpsSegment> validSegments
    ) {
        if (observedPointCount == 0) {
            return DrivingStateUnavailableReason.NO_RECENT_POINTS;
        }
        if (validPointCount == 0) {
            return DrivingStateUnavailableReason.ALL_POINTS_LOW_ACCURACY;
        }
        if (validPointCount < properties.minValidPoints()) {
            return DrivingStateUnavailableReason.INSUFFICIENT_POINTS;
        }
        if (observationSeconds < durationSeconds(properties.minObservationDuration())) {
            return DrivingStateUnavailableReason.INSUFFICIENT_OBSERVATION_TIME;
        }
        if (validSegments.isEmpty()) {
            return DrivingStateUnavailableReason.NO_VALID_SEGMENTS;
        }
        return null;
    }

    private Duration latestPointAge(Instant latestRecordedAt) {
        Duration age = Duration.between(latestRecordedAt, clock.instant());
        return age.isNegative() ? Duration.ZERO : age;
    }

    private double observationSeconds(Instant earliest, Instant latest) {
        if (earliest == null || latest == null) {
            return 0.0;
        }
        return durationSeconds(Duration.between(earliest, latest));
    }

    private double durationSeconds(Duration duration) {
        return duration.toNanos() / NANOS_PER_SECOND;
    }

    private Instant earlier(Instant current, Instant candidate) {
        return current == null || candidate.isBefore(current) ? candidate : current;
    }

    private Instant later(Instant current, Instant candidate) {
        return current == null || candidate.isAfter(current) ? candidate : current;
    }

    private int countTrue(boolean[] values) {
        int count = 0;
        for (boolean value : values) {
            if (value) {
                count++;
            }
        }
        return count;
    }
}
