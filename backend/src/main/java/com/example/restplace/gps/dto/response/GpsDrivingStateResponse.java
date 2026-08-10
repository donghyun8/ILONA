package com.example.restplace.gps.dto.response;

import com.example.restplace.common.response.ErrorResponse;
import com.example.restplace.gps.domain.DrivingState;
import com.example.restplace.gps.domain.DrivingStateUnavailableReason;
import com.example.restplace.gps.domain.DrivingStateStatus;

import java.time.Instant;

public record GpsDrivingStateResponse(
        boolean success,
        Data data,
        ErrorResponse error
) {

    public static GpsDrivingStateResponse from(DrivingState state) {
        return new GpsDrivingStateResponse(
                true,
                new Data(
                        state.state(),
                        state.calculable(),
                        state.speedMetersPerSecond(),
                        state.speedKilometersPerHour(),
                        state.bearingDegrees(),
                        state.stationary(),
                        state.confidence(),
                        state.observedPointCount(),
                        state.validPointCount(),
                        state.requiredPointCount(),
                        state.observationSeconds(),
                        state.requiredObservationSeconds(),
                        state.usedPointCount(),
                        state.ignoredPointCount(),
                        state.candidateSegmentCount(),
                        state.usedSegmentCount(),
                        state.ignoredSegmentCount(),
                        state.latestRecordedAt(),
                        state.unavailableReason()
                ),
                null
        );
    }

    public record Data(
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
    }
}
