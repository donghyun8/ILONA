package com.example.restplace.gps.domain;

import java.math.BigDecimal;
import java.time.Instant;

public record GpsLocation(
        BigDecimal latitude,
        BigDecimal longitude,
        Instant recordedAt,
        BigDecimal accuracyMeters
) {
}
