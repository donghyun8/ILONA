package com.example.restplace.place.external.koreaexpressway;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

import java.net.URI;
import java.time.Duration;

import static org.assertj.core.api.Assertions.assertThat;

class KoreaExpresswayPropertiesTest {

    private final ApplicationContextRunner contextRunner =
            new ApplicationContextRunner()
                    .withUserConfiguration(
                            KoreaExpresswayConfiguration.class
                    );

    @Test
    void bindsSafeDefaultsWithoutApiKey() {
        contextRunner.run(context -> {
            assertThat(context).hasNotFailed();
            KoreaExpresswayProperties properties = context.getBean(
                    KoreaExpresswayProperties.class
            );
            assertThat(properties.baseUrl())
                    .isEqualTo(URI.create("https://data.ex.co.kr"));
            assertThat(properties.hasApiKey()).isFalse();
            assertThat(properties.pageSize()).isEqualTo(100);
            assertThat(properties.maxPages()).isEqualTo(100);
            assertThat(properties.syncEnabled()).isFalse();
        });
    }

    @Test
    void bindsOverridesWithoutExposingApiKeyInToString() {
        contextRunner.withPropertyValues(
                "app.external.korea-expressway.base-url=https://mock.ex",
                "app.external.korea-expressway.api-key=sensitive-test-key",
                "app.external.korea-expressway.connect-timeout=1s",
                "app.external.korea-expressway.read-timeout=2s",
                "app.external.korea-expressway.page-size=50",
                "app.external.korea-expressway.max-pages=5",
                "app.external.korea-expressway.max-retries=1",
                "app.external.korea-expressway.retry-backoff=50ms",
                "app.external.korea-expressway.batch-size=150",
                "app.external.korea-expressway.sync-enabled=true"
        ).run(context -> {
            assertThat(context).hasNotFailed();
            KoreaExpresswayProperties properties = context.getBean(
                    KoreaExpresswayProperties.class
            );
            assertThat(properties.connectTimeout())
                    .isEqualTo(Duration.ofSeconds(1));
            assertThat(properties.readTimeout())
                    .isEqualTo(Duration.ofSeconds(2));
            assertThat(properties.pageSize()).isEqualTo(50);
            assertThat(properties.maxPages()).isEqualTo(5);
            assertThat(properties.batchSize()).isEqualTo(150);
            assertThat(properties.syncEnabled()).isTrue();
            assertThat(properties.toString())
                    .contains("apiKeyConfigured=true")
                    .doesNotContain("sensitive-test-key");
        });
    }
}
