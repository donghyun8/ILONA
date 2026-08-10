package com.example.restplace.gps.dto.response;

import com.example.restplace.common.response.ErrorResponse;
import com.example.restplace.gps.service.GpsLocationAcceptance;

import java.time.Instant;

public record GpsLocationResponse(
        boolean success,
        Data data,
        ErrorResponse error
) {

    public static GpsLocationResponse accepted(
            GpsLocationAcceptance acceptance
    ) {
        return new GpsLocationResponse(
                true,
                new Data(
                        true,
                        acceptance.bufferedLocationCount(),
                        acceptance.receivedAt(),
                        acceptance.deviceClockSkewSeconds()
                ),
                null
        );
    }

    public record Data(
            boolean accepted,
            int bufferedLocationCount,
            Instant receivedAt,
            Double deviceClockSkewSeconds
    ) {
    }
}
