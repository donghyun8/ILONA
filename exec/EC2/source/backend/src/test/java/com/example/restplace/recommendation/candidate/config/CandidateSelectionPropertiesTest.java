package com.example.restplace.recommendation.candidate.config;

import com.example.restplace.place.domain.PlaceCategory;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

import java.util.Arrays;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

class CandidateSelectionPropertiesTest {

    private final ApplicationContextRunner contextRunner =
            new ApplicationContextRunner()
                    .withUserConfiguration(
                            CandidateSelectionConfiguration.class
                    );

    @Test
    void bindsSafeJavaDefaultsWithoutYaml() {
        contextRunner.run(context -> {
            assertThat(context).hasNotFailed();
            CandidateSelectionProperties properties = context.getBean(
                    CandidateSelectionProperties.class
            );

            assertThat(properties.searchRadiusMeters()).isEqualTo(20_000.0);
            assertThat(properties.searchLimit()).isEqualTo(100);
            assertThat(properties.routingCandidateLimit()).isEqualTo(15);
            assertThat(properties.distanceWeight()).isEqualTo(30.0);
            assertThat(properties.directionWeight()).isEqualTo(20.0);
            assertThat(properties.minBearingDistanceMeters()).isEqualTo(1.0);
            assertThat(properties.typeScores())
                    .containsOnlyKeys(PlaceCategory.values())
                    .allSatisfy((category, score) ->
                            assertThat(score).isNotNegative()
                    );
        });
    }

    @Test
    void bindsEnvironmentStyleOverrides() {
        contextRunner
                .withPropertyValues(
                        "app.candidate-selection.search-radius-meters=15000",
                        "app.candidate-selection.search-limit=80",
                        "app.candidate-selection.routing-candidate-limit=12",
                        "app.candidate-selection.distance-weight=25",
                        "app.candidate-selection.direction-weight=10",
                        "app.candidate-selection.min-bearing-distance-meters=2",
                        "app.candidate-selection.type-scores.DROWSINESS_SHELTER=60",
                        "app.candidate-selection.type-scores.REST_AREA=55",
                        "app.candidate-selection.type-scores.PARKING=40",
                        "app.candidate-selection.type-scores.CAFE=20",
                        "app.candidate-selection.type-scores.CONVENIENCE_STORE=15"
                )
                .run(context -> {
                    assertThat(context).hasNotFailed();
                    CandidateSelectionProperties properties = context.getBean(
                            CandidateSelectionProperties.class
                    );
                    assertThat(properties.searchRadiusMeters()).isEqualTo(15_000);
                    assertThat(properties.searchLimit()).isEqualTo(80);
                    assertThat(properties.routingCandidateLimit()).isEqualTo(12);
                    assertThat(properties.distanceWeight()).isEqualTo(25);
                    assertThat(properties.directionWeight()).isEqualTo(10);
                    assertThat(properties.minBearingDistanceMeters()).isEqualTo(2);
                    assertThat(properties.typeScore(PlaceCategory.REST_AREA))
                            .isEqualTo(55);
                });
    }

    @Test
    void rejectsInvalidLimitsWeightsAndNonFiniteValues() {
        List<String[]> invalidProperties = List.of(
                new String[]{"app.candidate-selection.search-limit=0"},
                new String[]{"app.candidate-selection.search-limit=101"},
                new String[]{"app.candidate-selection.routing-candidate-limit=0"},
                new String[]{
                        "app.candidate-selection.search-limit=10",
                        "app.candidate-selection.routing-candidate-limit=11"
                },
                new String[]{"app.candidate-selection.routing-candidate-limit=21"},
                new String[]{"app.candidate-selection.search-radius-meters=0"},
                new String[]{"app.candidate-selection.search-radius-meters=100001"},
                new String[]{"app.candidate-selection.distance-weight=-1"},
                new String[]{"app.candidate-selection.direction-weight=NaN"},
                new String[]{
                        "app.candidate-selection.min-bearing-distance-meters=Infinity"
                }
        );

        for (String[] invalidPropertySet : invalidProperties) {
            contextRunner
                    .withPropertyValues(invalidPropertySet)
                    .run(context -> assertThat(context)
                            .as(Arrays.toString(invalidPropertySet))
                            .hasFailed());
        }
    }

    @Test
    void partialCategoryOverrideKeepsJavaDefaultsForOtherCategories() {
        contextRunner
                .withPropertyValues(
                        "app.candidate-selection.type-scores.REST_AREA=55"
                )
                .run(context -> {
                    assertThat(context).hasNotFailed();
                    CandidateSelectionProperties properties = context.getBean(
                            CandidateSelectionProperties.class
                    );
                    assertThat(properties.typeScore(PlaceCategory.REST_AREA))
                            .isEqualTo(55);
                    assertThat(properties.typeScores())
                            .containsOnlyKeys(PlaceCategory.values());
                });
    }

    @Test
    void rejectsInvalidCategoryScore() {
        contextRunner
                .withPropertyValues(
                        "app.candidate-selection.type-scores.DROWSINESS_SHELTER=50",
                        "app.candidate-selection.type-scores.REST_AREA=45",
                        "app.candidate-selection.type-scores.PARKING=30",
                        "app.candidate-selection.type-scores.CAFE=15",
                        "app.candidate-selection.type-scores.CONVENIENCE_STORE=-1"
                )
                .run(context -> assertThat(context).hasFailed());
    }
}
