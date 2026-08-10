package com.example.restplace.gps.calculator;

import com.example.restplace.gps.domain.GpsLocation;
import com.example.restplace.gps.domain.GpsSegment;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

class MedianSpeedCalculatorTest {

    private final MedianSpeedCalculator calculator = new MedianSpeedCalculator();

    @Test
    void oddCountUsesMiddleSpeed() {
        assertThat(calculator.medianMetersPerSecond(segments(4, 5, 6)))
                .hasValue(5.0);
    }

    @Test
    void evenCountAveragesTwoMiddleSpeeds() {
        assertThat(calculator.medianMetersPerSecond(segments(4, 5, 6, 100)))
                .hasValue(5.5);
    }

    @Test
    void emptyInputReturnsSafeEmptyResult() {
        assertThat(calculator.medianMetersPerSecond(List.of())).isEmpty();
    }

    private List<GpsSegment> segments(double... speeds) {
        GpsLocation point = new GpsLocation(
                BigDecimal.ZERO,
                BigDecimal.ZERO,
                Instant.EPOCH,
                null
        );
        return java.util.Arrays.stream(speeds)
                .mapToObj(speed -> new GpsSegment(point, point, speed, 1.0, speed))
                .toList();
    }
}
