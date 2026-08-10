package com.example.restplace.recommendation.candidate.policy;

import com.example.restplace.gps.calculator.BearingCalculator;
import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.place.query.NearbyPlace;
import com.example.restplace.recommendation.candidate.support.CandidateSelectionPropertiesTestFixture;
import org.junit.jupiter.api.Test;

import static com.example.restplace.recommendation.candidate.support.CandidateTestData.collectingContext;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.movingContext;
import static com.example.restplace.recommendation.candidate.support.CandidateTestData.place;
import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatIllegalArgumentException;
import static org.assertj.core.data.Offset.offset;

class CandidateRankingPolicyTest {

    private final CandidateRankingPolicy policy = policy();

    @Test
    void distanceContributionUsesRadiusClosenessAndClampsOutsideRadius() {
        assertThat(policy.distanceContribution(0.0)).isEqualTo(30.0);
        assertThat(policy.distanceContribution(10_000.0)).isEqualTo(15.0);
        assertThat(policy.distanceContribution(20_000.0)).isZero();
        assertThat(policy.distanceContribution(30_000.0)).isZero();
    }

    @Test
    void rejectsNegativeAndNonFiniteDistancesAtPolicyBoundary() {
        assertThatIllegalArgumentException()
                .isThrownBy(() -> policy.distanceContribution(-1.0));
        assertThatIllegalArgumentException()
                .isThrownBy(() -> policy.distanceContribution(Double.NaN));
        assertThatIllegalArgumentException()
                .isThrownBy(
                        () -> policy.distanceContribution(
                                Double.POSITIVE_INFINITY
                        )
                );
    }

    @Test
    void priorityScoreCombinesTypeDistanceAndDirection() {
        var east = place(
                1,
                PlaceCategory.REST_AREA,
                0.0,
                1.0,
                10_000.0
        );

        var candidate = policy.rank(movingContext(90.0, 1.0), east);

        assertThat(candidate.typePriorityScore()).isEqualTo(45.0);
        assertThat(candidate.distanceContribution()).isEqualTo(15.0);
        assertThat(candidate.directionContribution())
                .isCloseTo(20.0, offset(0.0001));
        assertThat(candidate.candidatePriorityScore())
                .isCloseTo(80.0, offset(0.0001));
        assertThat(candidate.place()).isSameAs(east);
    }

    @Test
    void uncertainDirectionKeepsRearCandidateWithZeroDirectionContribution() {
        NearbyPlace rear = place(
                1,
                PlaceCategory.REST_AREA,
                0.0,
                -1.0,
                500.0
        );

        var candidate = policy.rank(collectingContext(), rear);

        assertThat(candidate.directionApplied()).isFalse();
        assertThat(candidate.directionContribution()).isZero();
        assertThat(candidate.candidatePriorityScore()).isPositive();
    }

    private CandidateRankingPolicy policy() {
        var properties =
                CandidateSelectionPropertiesTestFixture.defaultProperties();
        return new CandidateRankingPolicy(
                properties,
                new PlaceTypePriorityPolicy(properties),
                new DirectionPolicy(new BearingCalculator(), properties)
        );
    }
}
