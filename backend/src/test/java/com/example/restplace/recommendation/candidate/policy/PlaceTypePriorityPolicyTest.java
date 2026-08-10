package com.example.restplace.recommendation.candidate.policy;

import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.recommendation.candidate.support.CandidateSelectionPropertiesTestFixture;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class PlaceTypePriorityPolicyTest {

    private final PlaceTypePriorityPolicy policy =
            new PlaceTypePriorityPolicy(
                    CandidateSelectionPropertiesTestFixture.defaultProperties()
            );

    @Test
    void appliesPriorityForEveryExistingPlaceCategory() {
        assertThat(policy.score(PlaceCategory.DROWSINESS_SHELTER))
                .isGreaterThan(policy.score(PlaceCategory.REST_AREA));
        assertThat(policy.score(PlaceCategory.REST_AREA))
                .isGreaterThan(policy.score(PlaceCategory.PARKING));
        assertThat(policy.score(PlaceCategory.PARKING))
                .isGreaterThan(policy.score(PlaceCategory.CAFE));
        assertThat(policy.score(PlaceCategory.CAFE))
                .isGreaterThan(
                        policy.score(PlaceCategory.CONVENIENCE_STORE)
                );
    }
}
