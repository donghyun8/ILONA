package com.example.restplace.routing.adapter.kakao;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

import java.util.Arrays;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

class KakaoMobilityRoutingPropertiesTest {

    private final ApplicationContextRunner contextRunner =
            new ApplicationContextRunner()
                    .withUserConfiguration(
                            KakaoMobilityRoutingConfiguration.class
                    );

    @Test
    void bindsFastTrackDefaultsWithoutRequiringApiKey() {
        contextRunner.run(context -> {
            assertThat(context).hasNotFailed();
            KakaoMobilityRoutingProperties properties = context.getBean(
                    KakaoMobilityRoutingProperties.class
            );

            assertThat(properties.hasApiKey()).isFalse();
            assertThat(properties.maxDestinations()).isEqualTo(5);
            assertThat(properties.radiusMeters()).isEqualTo(10_000);
            assertThat(properties.priority())
                    .isEqualTo(KakaoRoutingPriority.TIME);
            assertThat(properties.connectTimeout()).hasSeconds(3);
            assertThat(properties.readTimeout()).hasSeconds(8);
        });
    }

    @Test
    void bindsEnvironmentStyleOverridesAndRedactsApiKeyFromToString() {
        contextRunner.withPropertyValues(
                "app.routing.kakao.base-url=http://127.0.0.1:9090",
                "app.routing.kakao.rest-api-key=test-routing-key",
                "app.routing.kakao.connect-timeout=1s",
                "app.routing.kakao.read-timeout=2s",
                "app.routing.kakao.max-destinations=3",
                "app.routing.kakao.radius-meters=1000",
                "app.routing.kakao.priority=DISTANCE"
        ).run(context -> {
            assertThat(context).hasNotFailed();
            KakaoMobilityRoutingProperties properties = context.getBean(
                    KakaoMobilityRoutingProperties.class
            );
            assertThat(properties.maxDestinations()).isEqualTo(3);
            assertThat(properties.radiusMeters()).isEqualTo(1_000);
            assertThat(properties.priority())
                    .isEqualTo(KakaoRoutingPriority.DISTANCE);
            assertThat(properties.toString())
                    .contains("apiKeyConfigured=true")
                    .doesNotContain("test-routing-key");
        });
    }

    @Test
    void rejectsInvalidLimitsTimeoutsPriorityAndBaseUrl() {
        List<String[]> invalidProperties = List.of(
                new String[]{"app.routing.kakao.max-destinations=0"},
                new String[]{"app.routing.kakao.max-destinations=6"},
                new String[]{"app.routing.kakao.radius-meters=0"},
                new String[]{"app.routing.kakao.radius-meters=10001"},
                new String[]{"app.routing.kakao.connect-timeout=0s"},
                new String[]{"app.routing.kakao.read-timeout=-1s"},
                new String[]{"app.routing.kakao.priority=RECOMMEND"},
                new String[]{"app.routing.kakao.base-url=/relative"}
        );

        for (String[] invalidPropertySet : invalidProperties) {
            contextRunner
                    .withPropertyValues(invalidPropertySet)
                    .run(context -> assertThat(context)
                            .as(Arrays.toString(invalidPropertySet))
                            .hasFailed());
        }
    }
}
