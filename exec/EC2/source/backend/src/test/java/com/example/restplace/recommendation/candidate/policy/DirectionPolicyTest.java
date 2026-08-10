package com.example.restplace.recommendation.candidate.policy;

import com.example.restplace.gps.calculator.BearingCalculator;
import com.example.restplace.recommendation.candidate.domain.DirectionBand;
import com.example.restplace.recommendation.candidate.support.CandidateSelectionPropertiesTestFixture;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;

import java.util.stream.Stream;

import static com.example.restplace.place.domain.PlaceCategory.REST_AREA;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.collectingContext;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.movingContext;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.place;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.readyWithoutBearing;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.stationaryContext;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.data.Offset.offset;

class DirectionPolicyTest {

    private final DirectionPolicy policy = new DirectionPolicy(
            new BearingCalculator(),
            CandidateSelectionPropertiesTestFixture.defaultProperties()
    );

    @ParameterizedTest
    @MethodSource("angleDifferences")
    void calculatesMinimumNormalizedAngleDifference(
            double heading,
            double placeBearing,
            double expected
    ) {
        assertThat(policy.minimumAngleDifference(heading, placeBearing))
                .isCloseTo(expected, offset(0.0000001))
                .isBetween(0.0, 180.0);
    }

    static Stream<Arguments> angleDifferences() {
        return Stream.of(
                Arguments.of(10.0, 350.0, 20.0),
                Arguments.of(350.0, 10.0, 20.0),
                Arguments.of(0.0, 180.0, 180.0),
                Arguments.of(90.0, 270.0, 180.0),
                Arguments.of(45.0, 45.0, 0.0),
                Arguments.of(-10.0, 370.0, 20.0),
                Arguments.of(720.0, -180.0, 180.0)
        );
    }

    @ParameterizedTest
    @MethodSource("directionBands")
    void classifiesDirectionBandAtBoundaries(
            Double difference,
            DirectionBand expected
    ) {
        assertThat(policy.classify(difference)).isEqualTo(expected);
    }

    static Stream<Arguments> directionBands() {
        return Stream.of(
                Arguments.of(null, DirectionBand.UNKNOWN),
                Arguments.of(0.0, DirectionBand.FORWARD),
                Arguments.of(60.0, DirectionBand.FORWARD),
                Arguments.of(Math.nextUp(60.0), DirectionBand.SIDE),
                Arguments.of(120.0, DirectionBand.SIDE),
                Arguments.of(Math.nextUp(120.0), DirectionBand.REAR),
                Arguments.of(180.0, DirectionBand.REAR)
        );
    }

    @Test
    void cosineSignalIsPositiveForwardZeroSideAndNegativeRear() {
        assertThat(policy.rawDirectionSignal(0.0))
                .isCloseTo(1.0, offset(0.0000001));
        assertThat(policy.rawDirectionSignal(90.0))
                .isCloseTo(0.0, offset(0.0000001));
        assertThat(policy.rawDirectionSignal(180.0))
                .isCloseTo(-1.0, offset(0.0000001));
    }

    @Test
    void confidenceScalesDirectionContributionContinuously() {
        var east = place(1, REST_AREA, 0.0, 1.0, 1_000.0);

        var full = policy.assess(movingContext(90.0, 1.0), east);
        var half = policy.assess(movingContext(90.0, 0.5), east);
        var zero = policy.assess(movingContext(90.0, 0.0), east);

        assertThat(full.directionContribution()).isCloseTo(20.0, offset(0.0001));
        assertThat(half.directionContribution()).isCloseTo(10.0, offset(0.0001));
        assertThat(zero.directionContribution()).isZero();
        assertThat(full.directionBand()).isEqualTo(DirectionBand.FORWARD);
    }

    @Test
    void collectingStationaryAndMissingBearingDisableDirection() {
        var east = place(1, REST_AREA, 0.0, 1.0, 1_000.0);

        assertNotApplied(policy.assess(collectingContext(), east));
        assertNotApplied(policy.assess(stationaryContext(), east));
        assertNotApplied(policy.assess(readyWithoutBearing(), east));
    }

    @Test
    void effectivelySameLocationHasUnknownDirectionInsteadOfZeroBearing() {
        var same = place(1, REST_AREA, 0.0, 0.0, 0.5);

        var result = policy.assess(movingContext(90.0, 1.0), same);

        assertNotApplied(result);
        assertThat(result.bearingToPlaceDegrees()).isNull();
        assertThat(result.angleDifferenceDegrees()).isNull();
    }

    private void assertNotApplied(DirectionPolicy.DirectionAssessment result) {
        assertThat(result.directionApplied()).isFalse();
        assertThat(result.directionBand()).isEqualTo(DirectionBand.UNKNOWN);
        assertThat(result.directionContribution()).isZero();
    }
}
