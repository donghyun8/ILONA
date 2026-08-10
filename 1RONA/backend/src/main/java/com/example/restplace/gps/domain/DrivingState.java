package com.example.restplace.gps.domain;

import java.time.Instant;

public record DrivingState(
        DrivingStateStatus state,
        boolean calculable,
        Double speedMetersPerSecond,
        Double speedKilometersPerHour,
        Double bearingDegrees,
        Boolean stationary,
        Double confidence,
        int observedPointCount,
        int validPointCount,
        int requiredPointCount,
        double observationSeconds,
        double requiredObservationSeconds,
        int usedPointCount,
        int ignoredPointCount,
        int candidateSegmentCount,
        int usedSegmentCount,
        int ignoredSegmentCount,
        Instant latestRecordedAt,
        DrivingStateUnavailableReason unavailableReason
) {

    public static DrivingState ready(
            double speedMetersPerSecond,
            Double bearingDegrees,
            boolean stationary,
            double confidence,
            Counts counts,
            double observationSeconds,
            double requiredObservationSeconds,
            Instant latestRecordedAt
    ) {
        return new DrivingState(
                DrivingStateStatus.READY,
                true,
                speedMetersPerSecond,
                speedMetersPerSecond * 3.6,
                bearingDegrees,
                stationary,
                confidence,
                counts.observedPointCount(),
                counts.validPointCount(),
                counts.requiredPointCount(),
                observationSeconds,
                requiredObservationSeconds,
                counts.usedPointCount(),
                counts.ignoredPointCount(),
                counts.candidateSegmentCount(),
                counts.usedSegmentCount(),
                counts.ignoredSegmentCount(),
                latestRecordedAt,
                null
        );
    }

    public static DrivingState collecting(
            DrivingStateUnavailableReason reason,
            Counts counts,
            double observationSeconds,
            double requiredObservationSeconds,
            Instant latestRecordedAt
    ) {
        return new DrivingState(
                DrivingStateStatus.COLLECTING,
                false,
                null,
                null,
                null,
                null,
                null,
                counts.observedPointCount(),
                counts.validPointCount(),
                counts.requiredPointCount(),
                observationSeconds,
                requiredObservationSeconds,
                counts.usedPointCount(),
                counts.ignoredPointCount(),
                counts.candidateSegmentCount(),
                counts.usedSegmentCount(),
                counts.ignoredSegmentCount(),
                latestRecordedAt,
                reason
        );
    }

    public record Counts(
            int observedPointCount,
            int validPointCount,
            int requiredPointCount,
            int usedPointCount,
            int ignoredPointCount,
            int candidateSegmentCount,
            int usedSegmentCount,
            int ignoredSegmentCount
    ) {
    }
}
