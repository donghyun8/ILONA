package com.example.restplace.gps.calculator;

import com.example.restplace.gps.domain.GpsLocation;
import com.example.restplace.gps.support.GpsPropertiesTestFixture;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.Instant;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.data.Offset.offset;

class DirectionObservationCalculatorTest {

    private static final double METERS_PER_DEGREE =
            Math.PI * HaversineDistanceCalculator.EARTH_RADIUS_METERS / 180.0;

    private final DirectionObservationCalculator calculator =
            new DirectionObservationCalculator(
                    new HaversineDistanceCalculator(),
                    new BearingCalculator(),
                    GpsPropertiesTestFixture.defaultProperties()
            );

    @Test
    void tenMeterStepsCreateTwentyMeterDirectionWindows() {
        var observation = calculator.calculate(
                eastwardPoints(0, 10, 20, 30, 40),
                allValidEdges(5)
        );

        assertThat(observation.representativeBearingDegrees())
                .isCloseTo(90.0, offset(0.1));
        assertThat(observation.bearingSamplesDegrees()).hasSize(3);
        assertThat(observation.bearingSamplesDegrees())
                .allSatisfy(value -> assertThat(value).isCloseTo(90.0, offset(0.1)));
    }

    @Test
    void twoMeterStepsDoNotCreateDirectionWindows() {
        var observation = calculator.calculate(
                eastwardPoints(0, 2, 4, 6, 8),
                allValidEdges(5)
        );

        assertThat(observation.representativeBearingDegrees()).isNull();
        assertThat(observation.bearingSamplesDegrees()).isEmpty();
    }

    @Test
    void twentyFiveMeterStepsRemainValidDirectionEvidence() {
        var observation = calculator.calculate(
                eastwardPoints(0, 25, 50, 75, 100),
                allValidEdges(5)
        );

        assertThat(observation.representativeBearingDegrees()).isNotNull();
        assertThat(observation.bearingSamplesDegrees()).hasSize(4);
    }

    @Test
    void directionChangesHaveLowerCircularConsistencyThanStraightPath() {
        var straight = calculator.calculate(
                eastwardPoints(0, 25, 50, 75, 100),
                allValidEdges(5)
        );
        List<GpsLocation> turning = List.of(
                point(0, 0, 0),
                point(0, 25, 1),
                point(25, 25, 2),
                point(25, 0, 3),
                point(0, 0, 4)
        );
        var curved = calculator.calculate(turning, allValidEdges(5));

        assertThat(circularConsistency(straight.bearingSamplesDegrees()))
                .isCloseTo(1.0, offset(0.000001));
        assertThat(circularConsistency(curved.bearingSamplesDegrees()))
                .isLessThan(circularConsistency(straight.bearingSamplesDegrees()));
    }

    @Test
    void invalidEdgesBreakChainsAndCannotBeCrossed() {
        List<GpsLocation> points = eastwardPoints(0, 10, 20, 30, 40);

        var lowAccuracyBreak = calculator.calculate(
                points,
                new boolean[]{true, false, false, true}
        );
        var timeOrSpeedBreak = calculator.calculate(
                points,
                new boolean[]{true, true, false, true}
        );

        assertThat(lowAccuracyBreak.representativeBearingDegrees()).isNull();
        assertThat(lowAccuracyBreak.bearingSamplesDegrees()).isEmpty();
        assertThat(timeOrSpeedBreak.representativeBearingDegrees()).isNull();
        assertThat(timeOrSpeedBreak.bearingSamplesDegrees()).hasSize(1);
    }

    private List<GpsLocation> eastwardPoints(double... eastMeters) {
        java.util.ArrayList<GpsLocation> points = new java.util.ArrayList<>();
        for (int index = 0; index < eastMeters.length; index++) {
            points.add(point(0, eastMeters[index], index));
        }
        return points;
    }

    private GpsLocation point(double northMeters, double eastMeters, int seconds) {
        return new GpsLocation(
                BigDecimal.valueOf(northMeters / METERS_PER_DEGREE),
                BigDecimal.valueOf(eastMeters / METERS_PER_DEGREE),
                Instant.EPOCH.plusSeconds(seconds),
                BigDecimal.valueOf(5.0)
        );
    }

    private boolean[] allValidEdges(int pointCount) {
        boolean[] edges = new boolean[pointCount - 1];
        java.util.Arrays.fill(edges, true);
        return edges;
    }

    private double circularConsistency(List<Double> bearings) {
        double meanCos = bearings.stream()
                .mapToDouble(Math::toRadians)
                .map(Math::cos)
                .average()
                .orElse(0.0);
        double meanSin = bearings.stream()
                .mapToDouble(Math::toRadians)
                .map(Math::sin)
                .average()
                .orElse(0.0);
        return Math.hypot(meanCos, meanSin);
    }
}
