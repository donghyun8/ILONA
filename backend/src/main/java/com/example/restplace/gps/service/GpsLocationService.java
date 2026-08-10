package com.example.restplace.gps.service;

import com.example.restplace.gps.cache.GpsLocationBuffer;
import com.example.restplace.gps.domain.GpsLocation;
import com.example.restplace.gps.dto.request.GpsLocationRequest;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;

@Service
public class GpsLocationService {

    private static final Logger log = LoggerFactory.getLogger(
            GpsLocationService.class
    );
    private static final Duration SKEW_WARNING_THRESHOLD =
            Duration.ofSeconds(5);
    private static final double MILLIS_PER_SECOND = 1000.0;

    private final GpsLocationBuffer buffer;
    private final Clock clock;

    public GpsLocationService(
            GpsLocationBuffer buffer,
            Clock clock
    ) {
        this.buffer = buffer;
        this.clock = clock;
    }

    /**
     * 좌표를 버퍼에 저장한다.
     *
     * <p>기준 시각은 서버 수신 시각이다. 장치가 보낸 시각은 신뢰하지 않으며 검증에도 쓰지 않는다.
     * RTC가 없는 장치의 시계가 틀어져도 좌표는 정상 수신되어야 한다.
     */
    public GpsLocationAcceptance receive(GpsLocationRequest request) {
        Instant receivedAt = clock.instant();
        Double deviceClockSkewSeconds = deviceClockSkewSeconds(
                request,
                receivedAt
        );

        GpsLocation location = new GpsLocation(
                request.latitude(),
                request.longitude(),
                receivedAt,
                request.accuracyMeters()
        );

        return new GpsLocationAcceptance(
                buffer.add(location),
                receivedAt,
                deviceClockSkewSeconds
        );
    }

    private Double deviceClockSkewSeconds(
            GpsLocationRequest request,
            Instant receivedAt
    ) {
        if (request.deviceRecordedAt() == null) {
            return null;
        }
        Duration skew = Duration.between(
                receivedAt,
                request.deviceRecordedAt().toInstant()
        );
        double skewSeconds = skew.toMillis() / MILLIS_PER_SECOND;
        if (skew.abs().compareTo(SKEW_WARNING_THRESHOLD) > 0) {
            log.warn(
                    "Device clock skew exceeds threshold: "
                            + "skewSeconds={}, thresholdSeconds={}",
                    skewSeconds,
                    SKEW_WARNING_THRESHOLD.toSeconds()
            );
        }
        return skewSeconds;
    }
}
