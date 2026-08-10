package com.example.restplace.gps.calculator;

import com.example.restplace.gps.config.GpsProperties;
import com.example.restplace.gps.domain.GpsLocation;
import com.example.restplace.gps.domain.GpsSegment;
import com.example.restplace.gps.support.GpsPropertiesTestFixture;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.Duration;
import java.time.Instant;
import java.util.Optional;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.data.Offset.offset;

class GpsSegmentCalculatorTest {

    private static final Instant BASE_TIME = Instant.parse("2026-07-29T13:00:00Z");

    @Test
    void calculatesSegmentSpeedAndUnitConversionWithoutTruncatingTime() {
        GpsSegmentCalculator calculator = calculator(70.0, Duration.ofSeconds(10));
        GpsLocation previous = location(0.0, 0.0, 0.0);
        GpsLocation current = location(0.0, 0.0001, 0.5);

        GpsSegment segment = calculator.calculate(previous, current).orElseThrow();

        assertThat(segment.elapsedSeconds()).isEqualTo(0.5);
        assertThat(segment.speedMetersPerSecond()).isCloseTo(22.24, offset(0.1));
        assertThat(segment.speedKilometersPerHour())
                .isCloseTo(segment.speedMetersPerSecond() * 3.6, offset(0.000001));
    }

    @Test
    void excludesZeroAndReversedTimeSegments() {
        GpsSegmentCalculator calculator = calculator(70.0, Duration.ofSeconds(10));
        GpsLocation atOneSecond = location(0.0, 0.0, 1.0);

        assertThat(calculator.calculate(
                atOneSecond,
                location(0.0, 0.0001, 1.0)
        )).isEmpty();
        assertThat(calculator.calculate(
                atOneSecond,
                location(0.0, 0.0001, 0.5)
        )).isEmpty();
    }

    @Test
    void excludesSegmentsBeyondMaximumDuration() {
        GpsSegmentCalculator calculator = calculator(70.0, Duration.ofSeconds(10));

        Optional<GpsSegment> segment = calculator.calculate(
                location(0.0, 0.0, 0.0),
                location(0.0, 0.0001, 10.001)
        );

        assertThat(segment).isEmpty();
    }

    @Test
    void excludesSegmentsBeyondMaximumSpeed() {
        GpsSegmentCalculator calculator = calculator(10.0, Duration.ofSeconds(10));

        Optional<GpsSegment> segment = calculator.calculate(
                location(0.0, 0.0, 0.0),
                location(0.0, 0.001, 1.0)
        );

        assertThat(segment).isEmpty();
    }

    private GpsSegmentCalculator calculator(
            double maxSpeedMetersPerSecond,
            Duration maxSegmentDuration
    ) {
        GpsProperties properties = GpsPropertiesTestFixture.builder()
                .maxSpeedMetersPerSecond(maxSpeedMetersPerSecond)
                .maxSegmentDuration(maxSegmentDuration)
                .build();
        return new GpsSegmentCalculator(new HaversineDistanceCalculator(), properties);
    }

    private GpsLocation location(
            double latitude,
            double longitude,
            double secondsAfterBase
    ) {
        long seconds = (long) secondsAfterBase;
        long nanos = Math.round((secondsAfterBase - seconds) * 1_000_000_000.0);
        return new GpsLocation(
                BigDecimal.valueOf(latitude),
                BigDecimal.valueOf(longitude),
                BASE_TIME.plusSeconds(seconds).plusNanos(nanos),
                null
        );
    }
}
