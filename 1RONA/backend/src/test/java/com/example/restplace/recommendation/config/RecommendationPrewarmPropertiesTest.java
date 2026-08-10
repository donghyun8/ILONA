package com.example.restplace.recommendation.config;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

import java.time.Duration;

import static org.assertj.core.api.Assertions.assertThat;

class RecommendationPrewarmPropertiesTest {

    private final ApplicationContextRunner contextRunner =
            new ApplicationContextRunner()
                    .withUserConfiguration(RecommendationConfiguration.class);

    @Test
    void bindsPrewarmDefaults() {
        contextRunner.run(context -> {
            assertThat(context).hasNotFailed();
            RecommendationPrewarmProperties properties = context.getBean(
                    RecommendationPrewarmProperties.class
            );
            assertThat(properties.enabled()).isTrue();
            assertThat(properties.interval()).isEqualTo(Duration.ofSeconds(30));
            assertThat(properties.snapshotMaxAge())
                    .isEqualTo(Duration.ofSeconds(35));
            assertThat(properties.rateLimitedBackoff())
                    .isEqualTo(Duration.ofMinutes(5));
            assertThat(properties.authFailureBackoff())
                    .isEqualTo(Duration.ofMinutes(30));
        });
    }

    @Test
    void bindsValidOverrides() {
        contextRunner
                .withPropertyValues(
                        "app.recommendation.prewarm.enabled=false",
                        "app.recommendation.prewarm.interval=500ms",
                        "app.recommendation.prewarm.snapshot-max-age=3s",
                        "app.recommendation.prewarm.rate-limited-backoff=45s",
                        "app.recommendation.prewarm.auth-failure-backoff=2m"
                )
                .run(context -> {
                    assertThat(context).hasNotFailed();
                    RecommendationPrewarmProperties properties = context.getBean(
                            RecommendationPrewarmProperties.class
                    );
                    assertThat(properties.enabled()).isFalse();
                    assertThat(properties.interval())
                            .isEqualTo(Duration.ofMillis(500));
                    assertThat(properties.snapshotMaxAge())
                            .isEqualTo(Duration.ofSeconds(3));
                    assertThat(properties.rateLimitedBackoff())
                            .isEqualTo(Duration.ofSeconds(45));
                    assertThat(properties.authFailureBackoff())
                            .isEqualTo(Duration.ofMinutes(2));
                });
    }

    @Test
    void rejectsNonPositiveDurations() {
        contextRunner
                .withPropertyValues("app.recommendation.prewarm.interval=0s")
                .run(context -> assertThat(context).hasFailed());
        contextRunner
                .withPropertyValues(
                        "app.recommendation.prewarm.snapshot-max-age=-1s"
                )
                .run(context -> assertThat(context).hasFailed());
    }

    @Test
    void rejectsBackoffShorterThanInterval() {
        contextRunner
                .withPropertyValues(
                        "app.recommendation.prewarm.interval=30s",
                        "app.recommendation.prewarm.rate-limited-backoff=29s"
                )
                .run(context -> assertThat(context).hasFailed());
        contextRunner
                .withPropertyValues(
                        "app.recommendation.prewarm.interval=30s",
                        "app.recommendation.prewarm.auth-failure-backoff=29s"
                )
                .run(context -> assertThat(context).hasFailed());
    }

    @Test
    void rejectsNonPositiveBackoff() {
        contextRunner
                .withPropertyValues(
                        "app.recommendation.prewarm.rate-limited-backoff=0s"
                )
                .run(context -> assertThat(context).hasFailed());
    }

    @Test
    void rejectsSnapshotMaxAgeShorterThanInterval() {
        contextRunner
                .withPropertyValues(
                        "app.recommendation.prewarm.interval=5s",
                        "app.recommendation.prewarm.snapshot-max-age=4s"
                )
                .run(context -> assertThat(context).hasFailed());
    }
}
