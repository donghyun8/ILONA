package com.example.restplace.recommendation.config;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

import static org.assertj.core.api.Assertions.assertThat;

class RecommendationPropertiesTest {

    private final ApplicationContextRunner contextRunner =
            new ApplicationContextRunner()
                    .withUserConfiguration(RecommendationConfiguration.class);

    @Test
    void bindsFastTrackDefaultOfThree() {
        contextRunner.run(context -> {
            assertThat(context).hasNotFailed();
            assertThat(context.getBean(RecommendationProperties.class)
                    .maxResults()).isEqualTo(3);
        });
    }

    @Test
    void bindsValidOverride() {
        contextRunner
                .withPropertyValues("app.recommendation.max-results=2")
                .run(context -> {
                    assertThat(context).hasNotFailed();
                    assertThat(context.getBean(
                            RecommendationProperties.class
                    ).maxResults()).isEqualTo(2);
                });
    }

    @Test
    void rejectsValuesOutsideOneThroughThree() {
        contextRunner
                .withPropertyValues("app.recommendation.max-results=0")
                .run(context -> assertThat(context).hasFailed());
        contextRunner
                .withPropertyValues("app.recommendation.max-results=4")
                .run(context -> assertThat(context).hasFailed());
    }
}
