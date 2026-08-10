package com.example.restplace.gps.service;

import com.example.restplace.gps.cache.GpsLocationBuffer;
import com.example.restplace.gps.calculator.BearingCalculator;
import com.example.restplace.gps.calculator.DirectionObservationCalculator;
import com.example.restplace.gps.calculator.GpsSegmentCalculator;
import com.example.restplace.gps.calculator.HaversineDistanceCalculator;
import com.example.restplace.gps.calculator.MedianSpeedCalculator;
import com.example.restplace.gps.config.GpsProperties;
import com.example.restplace.gps.domain.DrivingState;
import com.example.restplace.gps.domain.DrivingStateStatus;
import com.example.restplace.gps.domain.DrivingStateUnavailableReason;
import com.example.restplace.gps.domain.GpsLocation;
import com.example.restplace.gps.policy.ConfidencePolicy;
import com.example.restplace.gps.policy.GpsQualityPolicy;
import com.example.restplace.gps.policy.StationaryPolicy;
import com.example.restplace.gps.support.GpsPropertiesTestFixture;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.data.Offset.offset;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.when;

class DrivingStateServiceTest {

    private static final Instant BASE_TIME = Instant.parse("2026-07-29T13:00:00Z");
    private static final double METERS_PER_LONGITUDE_DEGREE_AT_EQUATOR =
            Math.PI * 6_371_000.0 / 180.0;

    @Test
    void zeroPointsAreCollecting() {
        DrivingState state = calculate(List.of());

        assertCollecting(state, DrivingStateUnavailableReason.NO_RECENT_POINTS);
        assertThat(state.observedPointCount()).isZero();
    }

    @Test
    void onePointIsCollecting() {
        DrivingState state = calculate(List.of(pointMeters(0, 0, null)));

        assertCollecting(state, DrivingStateUnavailableReason.INSUFFICIENT_POINTS);
    }

    @Test
    void twoPointsAreCollecting() {
        DrivingState state = calculate(pointsAtMeters(0, 5));

        assertCollecting(state, DrivingStateUnavailableReason.INSUFFICIENT_POINTS);
        assertThat(state.validPointCount()).isEqualTo(2);
    }

    @Test
    void fourPointsAreCollecting() {
        DrivingState state = calculate(pointsAtMeters(0, 5, 10, 15));

        assertCollecting(state, DrivingStateUnavailableReason.INSUFFICIENT_POINTS);
        assertThat(state.validPointCount()).isEqualTo(4);
    }

    @Test
    void fivePointsUnderMinimumObservationTimeAreCollecting() {
        List<GpsLocation> points = new ArrayList<>();
        for (int index = 0; index < 5; index++) {
            points.add(pointMeters(index, index * 0.2, 5.0));
        }

        DrivingState state = calculate(points);

        assertCollecting(
                state,
                DrivingStateUnavailableReason.INSUFFICIENT_OBSERVATION_TIME
        );
        assertThat(state.observationSeconds()).isCloseTo(0.8, offset(0.000001));
        assertThat(state.stationary()).isNull();
    }

    @Test
    void fivePointsOverMinimumObservationTimeAreReady() {
        DrivingState state = calculate(pointsAtMeters(0, 10, 20, 30, 40));

        assertThat(state.state()).isEqualTo(DrivingStateStatus.READY);
        assertThat(state.calculable()).isTrue();
        assertThat(state.usedPointCount()).isEqualTo(5);
        assertThat(state.usedSegmentCount()).isEqualTo(4);
        assertThat(state.confidence()).isBetween(0.0, 1.0);
    }

    @Test
    void representativeSpeedIsMedianOfValidSegmentSpeeds() {
        DrivingState state = calculate(pointsAtMeters(0, 4, 9, 15, 22));

        assertThat(state.speedMetersPerSecond()).isCloseTo(5.5, offset(0.01));
        assertThat(state.speedKilometersPerHour())
                .isCloseTo(19.8, offset(0.05));
    }

    @Test
    void oneGpsSpikeDoesNotDistortMedianSpeed() {
        DrivingState state = calculate(pointsAtMeters(0, 5, 10, 1_000, 15, 20, 25));

        assertThat(state.state()).isEqualTo(DrivingStateStatus.READY);
        assertThat(state.speedMetersPerSecond()).isCloseTo(5.0, offset(0.02));
        assertThat(state.usedSegmentCount()).isEqualTo(4);
        assertThat(state.ignoredSegmentCount()).isEqualTo(2);
    }

    @Test
    void bearingUsesNearestPastPointAtLeastTwentyMetersFromLatest() {
        DrivingState state = calculate(pointsAtMeters(0, 10, 20, 30, 40));

        assertThat(state.bearingDegrees()).isCloseTo(90.0, offset(0.1));
    }

    @Test
    void movementUnderTwentyMetersHasNoBearing() {
        DrivingState state = calculate(pointsAtMeters(0, 2, 4, 6, 8));
        DrivingState urban = calculate(pointsAtMeters(0, 10, 20, 30, 40));
        DrivingState directional = calculate(pointsAtMeters(0, 25, 50, 75, 100));

        assertThat(state.state()).isEqualTo(DrivingStateStatus.READY);
        assertThat(state.stationary()).isFalse();
        assertThat(state.bearingDegrees()).isNull();
        assertThat(state.confidence()).isBetween(0.0, 1.0);
        assertThat(urban.bearingDegrees()).isNotNull();
        assertThat(directional.bearingDegrees()).isNotNull();
        assertThat(urban.confidence()).isGreaterThan(0.9);
        assertThat(directional.confidence()).isGreaterThan(0.9);
        assertThat(urban.confidence()).isGreaterThan(state.confidence());
        assertThat(urban.confidence() - state.confidence()).isGreaterThanOrEqualTo(
                0.10
        );
        assertThat(state.confidence()).isLessThan(directional.confidence());
    }

    @Test
    void changingDirectionsHaveLowerConfidenceThanStraightMovement() {
        DrivingState straight = calculate(pointsAtMeters(0, 25, 50, 75, 100));
        DrivingState turning = calculate(List.of(
                pointAtMeters(0, 0, 0, 5.0),
                pointAtMeters(0, 25, 1, 5.0),
                pointAtMeters(25, 25, 2, 5.0),
                pointAtMeters(25, 0, 3, 5.0),
                pointAtMeters(0, 0, 4, 5.0)
        ));

        assertThat(straight.bearingDegrees()).isCloseTo(90.0, offset(0.1));
        assertThat(turning.bearingDegrees()).isCloseTo(180.0, offset(0.1));
        assertThat(turning.confidence()).isLessThan(straight.confidence());
    }

    @Test
    void enoughStationaryObservationsAreReadyAndStationary() {
        DrivingState state = calculate(pointsAtMeters(0, 0.1, 0.2, 0.3, 0.4));

        assertThat(state.state()).isEqualTo(DrivingStateStatus.READY);
        assertThat(state.stationary()).isTrue();
        assertThat(state.bearingDegrees()).isNull();
    }

    @Test
    void lowAccuracyMiddlePointDoesNotCreateNonAdjacentSegment() {
        List<GpsLocation> points = List.of(
                pointMeters(0, 0, 5.0),
                pointMeters(5, 1, 100.0),
                pointMeters(10, 2, 5.0),
                pointMeters(15, 3, 5.0),
                pointMeters(20, 4, 5.0),
                pointMeters(25, 5, 5.0)
        );

        DrivingState state = calculate(points);

        assertThat(state.state()).isEqualTo(DrivingStateStatus.READY);
        assertThat(state.validPointCount()).isEqualTo(5);
        assertThat(state.candidateSegmentCount()).isEqualTo(5);
        assertThat(state.usedSegmentCount()).isEqualTo(3);
        assertThat(state.ignoredSegmentCount()).isEqualTo(2);
        assertThat(state.usedPointCount()).isEqualTo(4);
        assertThat(state.ignoredPointCount()).isEqualTo(2);
        assertThat(state.bearingDegrees()).isNull();
    }

    @Test
    void countsAlwaysAccountForObservedPointsAndCandidateSegments() {
        DrivingState state = calculate(List.of(
                pointMeters(0, 0, 5.0),
                pointMeters(5, 1, 100.0),
                pointMeters(10, 2, 5.0),
                pointMeters(1_000, 3, 5.0),
                pointMeters(15, 4, 5.0),
                pointMeters(20, 5, 5.0)
        ));

        assertThat(state.usedPointCount() + state.ignoredPointCount())
                .isEqualTo(state.observedPointCount());
        assertThat(state.usedSegmentCount() + state.ignoredSegmentCount())
                .isEqualTo(state.candidateSegmentCount());
    }

    @Test
    void allLowAccuracyPointsAreCollectingWithCompleteAccounting() {
        DrivingState state = calculate(List.of(
                pointMeters(0, 0, 100.0),
                pointMeters(5, 1, 100.0)
        ));

        assertCollecting(
                state,
                DrivingStateUnavailableReason.ALL_POINTS_LOW_ACCURACY
        );
        assertThat(state.observedPointCount()).isEqualTo(2);
        assertThat(state.validPointCount()).isZero();
        assertThat(state.ignoredPointCount()).isEqualTo(2);
        assertThat(state.candidateSegmentCount()).isEqualTo(1);
        assertThat(state.ignoredSegmentCount()).isEqualTo(1);
    }

    @Test
    void reversedAndIdenticalTimesAreIgnored() {
        DrivingState state = calculate(List.of(
                pointMeters(0, 0, 5.0),
                pointMeters(5, 1, 5.0),
                pointMeters(10, 1, 5.0),
                pointMeters(15, 0.5, 5.0),
                pointMeters(20, 4, 5.0)
        ));

        assertThat(state.state()).isEqualTo(DrivingStateStatus.READY);
        assertThat(state.usedSegmentCount()).isEqualTo(2);
        assertThat(state.ignoredSegmentCount()).isEqualTo(2);
    }

    @Test
    void invalidTimeEdgesCannotBeCrossedForDirectionEvidence() {
        DrivingState state = calculate(List.of(
                pointMeters(0, 0, 5.0),
                pointMeters(10, 1, 5.0),
                pointMeters(20, 1, 5.0),
                pointMeters(30, 4, 5.0),
                pointMeters(40, 4, 5.0)
        ));

        assertThat(state.state()).isEqualTo(DrivingStateStatus.READY);
        assertThat(state.stationary()).isFalse();
        assertThat(state.usedSegmentCount()).isEqualTo(2);
        assertThat(state.bearingDegrees()).isNull();
    }

    @Test
    void excessiveSpeedEdgesCannotBeCrossedForDirectionEvidence() {
        DrivingState state = calculate(List.of(
                pointMeters(0, 0, 5.0),
                pointMeters(10, 1, 5.0),
                pointMeters(1_000, 2, 5.0),
                pointMeters(20, 3, 5.0),
                pointMeters(30, 4, 5.0)
        ));

        assertThat(state.state()).isEqualTo(DrivingStateStatus.READY);
        assertThat(state.stationary()).isFalse();
        assertThat(state.usedSegmentCount()).isEqualTo(2);
        assertThat(state.bearingDegrees()).isNull();
    }

    @Test
    void degradedSegmentsLowerConfidence() {
        DrivingState healthy = calculate(pointsAtMeters(0, 5, 10, 15, 20, 25, 30));
        DrivingState degraded = calculate(List.of(
                pointMeters(0, 0, 5.0),
                pointMeters(5, 1, 100.0),
                pointMeters(10, 2, 5.0),
                pointMeters(15, 3, 5.0),
                pointMeters(20, 4, 5.0),
                pointMeters(25, 5, 100.0),
                pointMeters(30, 6, 5.0)
        ));

        assertThat(healthy.confidence()).isBetween(0.0, 1.0);
        assertThat(degraded.confidence()).isBetween(0.0, 1.0);
        assertThat(degraded.confidence()).isLessThan(healthy.confidence());
    }

    @Test
    void latestLowAccuracyPointDoesNotRefreshConfidence() {
        DrivingState validOnly = calculate(pointsAtMeters(0, 25, 50, 75, 100));
        DrivingState lowAccuracyLatest = calculate(List.of(
                pointMeters(0, 0, 5.0),
                pointMeters(25, 1, 5.0),
                pointMeters(50, 2, 5.0),
                pointMeters(75, 3, 5.0),
                pointMeters(100, 4, 5.0),
                pointMeters(125, 6, 100.0)
        ));

        assertThat(validOnly.confidence()).isCloseTo(0.96, offset(0.000001));
        assertThat(lowAccuracyLatest.confidence()).isCloseTo(
                0.90,
                offset(0.000001)
        );
        assertThat(lowAccuracyLatest.confidence()).isLessThan(validOnly.confidence());
        assertThat(lowAccuracyLatest.latestRecordedAt())
                .isEqualTo(BASE_TIME.plusSeconds(6));
    }

    @Test
    void bufferSnapshotIsReadExactlyOnce() {
        GpsLocationBuffer buffer = mock(GpsLocationBuffer.class);
        when(buffer.snapshot()).thenReturn(pointsAtMeters(0, 5, 10, 15, 20));

        service(buffer).currentState();

        verify(buffer, times(1)).snapshot();
    }

    @Test
    void currentContextUsesLatestUsableLocationFromSameSingleSnapshot() {
        GpsLocationBuffer buffer = mock(GpsLocationBuffer.class);
        List<GpsLocation> snapshot = List.of(
                pointMeters(0, 0, 5.0),
                pointMeters(10, 1, 5.0),
                pointMeters(20, 2, 100.0)
        );
        when(buffer.snapshot()).thenReturn(snapshot);

        var context = service(buffer).currentContext();

        assertThat(context.latestValidLocation()).isSameAs(snapshot.get(1));
        assertThat(context.latitude())
                .isEqualByComparingTo(snapshot.get(1).latitude());
        assertThat(context.longitude())
                .isEqualByComparingTo(snapshot.get(1).longitude());
        assertThat(context.latestRecordedAt())
                .isEqualTo(snapshot.get(1).recordedAt());
        assertThat(context.state()).isEqualTo(DrivingStateStatus.COLLECTING);
        verify(buffer, times(1)).snapshot();
    }

    private void assertCollecting(
            DrivingState state,
            DrivingStateUnavailableReason reason
    ) {
        assertThat(state.state()).isEqualTo(DrivingStateStatus.COLLECTING);
        assertThat(state.calculable()).isFalse();
        assertThat(state.confidence()).isNull();
        assertThat(state.stationary()).isNull();
        assertThat(state.unavailableReason()).isEqualTo(reason);
    }

    private DrivingState calculate(List<GpsLocation> points) {
        GpsLocationBuffer buffer = mock(GpsLocationBuffer.class);
        when(buffer.snapshot()).thenReturn(points);
        return service(buffer).currentState();
    }

    private DrivingStateService service(GpsLocationBuffer buffer) {
        GpsProperties properties = properties();
        HaversineDistanceCalculator distanceCalculator =
                new HaversineDistanceCalculator();
        return new DrivingStateService(
                buffer,
                new GpsQualityPolicy(properties),
                new GpsSegmentCalculator(distanceCalculator, properties),
                new DirectionObservationCalculator(
                        distanceCalculator,
                        new BearingCalculator(),
                        properties
                ),
                new MedianSpeedCalculator(),
                new StationaryPolicy(properties),
                new ConfidencePolicy(properties),
                properties,
                Clock.fixed(BASE_TIME.plusSeconds(7), ZoneOffset.UTC)
        );
    }

    private GpsProperties properties() {
        return GpsPropertiesTestFixture.defaultProperties();
    }

    private List<GpsLocation> pointsAtMeters(double... eastMeters) {
        List<GpsLocation> points = new ArrayList<>();
        for (int index = 0; index < eastMeters.length; index++) {
            points.add(pointMeters(eastMeters[index], index, 5.0));
        }
        return points;
    }

    private GpsLocation pointMeters(
            double eastMeters,
            double secondsAfterBase,
            Double accuracyMeters
    ) {
        return pointAtMeters(
                0,
                eastMeters,
                secondsAfterBase,
                accuracyMeters
        );
    }

    private GpsLocation pointAtMeters(
            double northMeters,
            double eastMeters,
            double secondsAfterBase,
            Double accuracyMeters
    ) {
        long seconds = (long) secondsAfterBase;
        long nanos = Math.round((secondsAfterBase - seconds) * 1_000_000_000.0);
        return new GpsLocation(
                BigDecimal.valueOf(
                        northMeters / METERS_PER_LONGITUDE_DEGREE_AT_EQUATOR
                ),
                BigDecimal.valueOf(eastMeters / METERS_PER_LONGITUDE_DEGREE_AT_EQUATOR),
                BASE_TIME.plusSeconds(seconds).plusNanos(nanos),
                accuracyMeters == null ? null : BigDecimal.valueOf(accuracyMeters)
        );
    }
}
