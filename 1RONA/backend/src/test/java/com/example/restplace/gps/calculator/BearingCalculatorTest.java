package com.example.restplace.gps.calculator;

import com.example.restplace.gps.domain.GpsLocation;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.Instant;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.data.Offset.offset;

class BearingCalculatorTest {

    private final BearingCalculator calculator = new BearingCalculator();

    @Test
    void calculatesCardinalDirections() {
        GpsLocation origin = location(0.0, 0.0);

        assertThat(calculator.bearingDegrees(origin, location(1.0, 0.0)))
                .isCloseTo(0.0, offset(0.001));
        assertThat(calculator.bearingDegrees(origin, location(0.0, 1.0)))
                .isCloseTo(90.0, offset(0.001));
        assertThat(calculator.bearingDegrees(origin, location(-1.0, 0.0)))
                .isCloseTo(180.0, offset(0.001));
        assertThat(calculator.bearingDegrees(origin, location(0.0, -1.0)))
                .isCloseTo(270.0, offset(0.001));
    }

    @Test
    void resultIsAlwaysNormalizedToHalfOpenCircle() {
        GpsLocation origin = location(0.0, 0.0);

        for (GpsLocation destination : new GpsLocation[]{
                location(1.0, 1.0),
                location(-1.0, 1.0),
                location(-1.0, -1.0),
                location(1.0, -1.0)
        }) {
            assertThat(calculator.bearingDegrees(origin, destination))
                    .isGreaterThanOrEqualTo(0.0)
                    .isLessThan(360.0);
        }
    }

    @Test
    void normalizesDirectionImmediatelyWestOfNorthNear360Degrees() {
        double bearing = calculator.bearingDegrees(
                location(0.0, 0.0),
                location(1.0, -0.0001)
        );

        assertThat(bearing).isGreaterThan(359.0).isLessThan(360.0);
    }

    private GpsLocation location(double latitude, double longitude) {
        return new GpsLocation(
                BigDecimal.valueOf(latitude),
                BigDecimal.valueOf(longitude),
                Instant.EPOCH,
                null
        );
    }
}
