package com.example.restplace.gps.calculator;

import com.example.restplace.gps.domain.GpsLocation;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.Instant;

import static org.assertj.core.api.Assertions.assertThat;

class HaversineDistanceCalculatorTest {

    private final HaversineDistanceCalculator calculator =
            new HaversineDistanceCalculator();

    @Test
    void identicalCoordinatesHaveZeroDistance() {
        GpsLocation point = location(37.5665, 126.9780);

        assertThat(calculator.distanceMeters(point, point)).isCloseTo(0.0, within(0.001));
    }

    @Test
    void distanceBetweenSeoulAndBusanMatchesKnownApproximation() {
        double distance = calculator.distanceMeters(
                location(37.5665, 126.9780),
                location(35.1796, 129.0756)
        );

        assertThat(distance).isCloseTo(325_000.0, within(5_000.0));
    }

    @Test
    void veryCloseCoordinatesProduceSmallNonNegativeDistance() {
        double distance = calculator.distanceMeters(
                location(37.0, 127.0),
                location(37.000001, 127.0)
        );

        assertThat(distance).isBetween(0.10, 0.12);
    }

    @Test
    void antimeridianCrossingUsesShortDistance() {
        double distance = calculator.distanceMeters(
                location(0.0, 179.999),
                location(0.0, -179.999)
        );

        assertThat(distance).isCloseTo(222.4, within(1.0));
    }

    @Test
    void equatorAndPrimeMeridianCrossingsRemainNonNegative() {
        double equatorCrossing = calculator.distanceMeters(
                location(-0.001, 127.0),
                location(0.001, 127.0)
        );
        double primeMeridianCrossing = calculator.distanceMeters(
                location(37.0, -0.001),
                location(37.0, 0.001)
        );

        assertThat(equatorCrossing).isPositive();
        assertThat(primeMeridianCrossing).isPositive();
    }

    private GpsLocation location(double latitude, double longitude) {
        return new GpsLocation(
                BigDecimal.valueOf(latitude),
                BigDecimal.valueOf(longitude),
                Instant.EPOCH,
                null
        );
    }

    private org.assertj.core.data.Offset<Double> within(double value) {
        return org.assertj.core.data.Offset.offset(value);
    }
}
