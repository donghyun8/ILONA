package com.example.restplace.recommendation.candidate.support;

import com.example.restplace.gps.domain.CurrentDrivingContext;
import com.example.restplace.gps.domain.DrivingState;
import com.example.restplace.gps.domain.DrivingStateStatus;
import com.example.restplace.gps.domain.DrivingStateUnavailableReason;
import com.example.restplace.gps.domain.GpsLocation;
import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.place.query.NearbyPlace;

import java.math.BigDecimal;
import java.time.Instant;

public final class CandidateTestData {

    public static final Instant RECORDED_AT =
            Instant.parse("2026-07-30T00:00:00Z");
    private static final DrivingState.Counts READY_COUNTS =
            new DrivingState.Counts(5, 5, 5, 5, 0, 4, 4, 0);
    private static final DrivingState.Counts COLLECTING_COUNTS =
            new DrivingState.Counts(1, 1, 5, 0, 1, 0, 0, 0);

    private CandidateTestData() {
    }

    public static CurrentDrivingContext movingContext(
            double bearingDegrees,
            double confidence
    ) {
        return context(readyState(bearingDegrees, false, confidence));
    }

    public static CurrentDrivingContext stationaryContext() {
        return context(readyState(90.0, true, 1.0));
    }

    public static CurrentDrivingContext readyWithoutBearing() {
        return context(readyState(null, false, 0.8));
    }

    public static CurrentDrivingContext collectingContext() {
        DrivingState state = DrivingState.collecting(
                DrivingStateUnavailableReason.INSUFFICIENT_POINTS,
                COLLECTING_COUNTS,
                0.0,
                4.0,
                RECORDED_AT
        );
        return context(state);
    }

    public static CurrentDrivingContext noLocationContext() {
        DrivingState state = DrivingState.collecting(
                DrivingStateUnavailableReason.NO_RECENT_POINTS,
                new DrivingState.Counts(0, 0, 5, 0, 0, 0, 0, 0),
                0.0,
                4.0,
                null
        );
        return new CurrentDrivingContext(null, state);
    }

    public static NearbyPlace place(
            long id,
            PlaceCategory category,
            double latitude,
            double longitude,
            double distanceMeters
    ) {
        return new NearbyPlace(
                id,
                "TEST",
                "external-" + id,
                "장소 " + id,
                category,
                latitude,
                longitude,
                null,
                "UNKNOWN",
                "UNKNOWN",
                false,
                true,
                false,
                true,
                Instant.EPOCH,
                Instant.EPOCH,
                distanceMeters
        );
    }

    private static CurrentDrivingContext context(DrivingState state) {
        return new CurrentDrivingContext(
                new GpsLocation(
                        BigDecimal.ZERO,
                        BigDecimal.ZERO,
                        RECORDED_AT,
                        BigDecimal.valueOf(5.0)
                ),
                state
        );
    }

    private static DrivingState readyState(
            Double bearingDegrees,
            boolean stationary,
            double confidence
    ) {
        return new DrivingState(
                DrivingStateStatus.READY,
                true,
                stationary ? 0.0 : 10.0,
                stationary ? 0.0 : 36.0,
                bearingDegrees,
                stationary,
                confidence,
                READY_COUNTS.observedPointCount(),
                READY_COUNTS.validPointCount(),
                READY_COUNTS.requiredPointCount(),
                4.0,
                4.0,
                READY_COUNTS.usedPointCount(),
                READY_COUNTS.ignoredPointCount(),
                READY_COUNTS.candidateSegmentCount(),
                READY_COUNTS.usedSegmentCount(),
                READY_COUNTS.ignoredSegmentCount(),
                RECORDED_AT,
                null
        );
    }
}
