package com.example.restplace.gps.config;

import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

import java.time.Duration;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

class GpsPropertiesTest {

    private final ApplicationContextRunner contextRunner =
            new ApplicationContextRunner()
                    .withUserConfiguration(GpsConfiguration.class);

    @Test
    void bindsSafeJavaDefaultsWithoutYaml() {
        contextRunner.run(context -> {
            assertThat(context).hasNotFailed();
            GpsProperties properties = context.getBean(GpsProperties.class);
            assertThat(properties.bufferSize()).isEqualTo(15);
            assertThat(properties.maxAge()).isEqualTo(Duration.ofSeconds(15));
            assertThat(properties.maxAccuracyMeters()).isEqualTo(50.0);
            assertThat(properties.maxSpeedMetersPerSecond()).isEqualTo(55.5556);
            assertThat(properties.minBearingDisplacementMeters()).isEqualTo(20.0);
            assertThat(properties.maxSegmentDuration()).isEqualTo(Duration.ofSeconds(10));
            assertThat(properties.stationarySpeedThresholdMetersPerSecond())
                    .isEqualTo(1.0);
            assertThat(properties.stationaryDistanceThresholdMeters()).isEqualTo(5.0);
            assertThat(properties.minValidPoints()).isEqualTo(5);
            assertThat(properties.minObservationDuration()).isEqualTo(
                    Duration.ofSeconds(4)
            );
        });
    }

    @Test
    void bindsPropertyOverrides() {
        contextRunner
                .withPropertyValues(
                        "app.gps.buffer-size=9",
                        "app.gps.max-age=12s",
                        "app.gps.max-accuracy-meters=25.5",
                        "app.gps.max-speed-meters-per-second=60.0",
                        "app.gps.min-bearing-displacement-meters=18.0",
                        "app.gps.max-segment-duration=7s",
                        "app.gps.stationary-speed-threshold-meters-per-second=0.7",
                        "app.gps.stationary-distance-threshold-meters=4.0",
                        "app.gps.min-valid-points=6",
                        "app.gps.min-observation-duration=5s"
                )
                .run(context -> {
                    assertThat(context).hasNotFailed();
                    GpsProperties properties = context.getBean(GpsProperties.class);
                    assertThat(properties.bufferSize()).isEqualTo(9);
                    assertThat(properties.maxAge()).isEqualTo(Duration.ofSeconds(12));
                    assertThat(properties.maxAccuracyMeters()).isEqualTo(25.5);
                    assertThat(properties.maxSpeedMetersPerSecond()).isEqualTo(60.0);
                    assertThat(properties.minBearingDisplacementMeters()).isEqualTo(18.0);
                    assertThat(properties.maxSegmentDuration()).isEqualTo(
                            Duration.ofSeconds(7)
                    );
                    assertThat(properties.stationarySpeedThresholdMetersPerSecond())
                            .isEqualTo(0.7);
                    assertThat(properties.stationaryDistanceThresholdMeters())
                            .isEqualTo(4.0);
                    assertThat(properties.minValidPoints()).isEqualTo(6);
                    assertThat(properties.minObservationDuration()).isEqualTo(
                            Duration.ofSeconds(5)
                    );
                });
    }

    @Test
    void invalidZeroOrNegativeValuesFailBinding() {
        List<String> invalidProperties = List.of(
                "app.gps.buffer-size=0",
                "app.gps.max-age=0s",
                "app.gps.max-accuracy-meters=0",
                "app.gps.max-speed-meters-per-second=-1",
                "app.gps.min-bearing-displacement-meters=-1",
                "app.gps.max-segment-duration=0s",
                "app.gps.stationary-speed-threshold-meters-per-second=-1",
                "app.gps.stationary-distance-threshold-meters=-1",
                "app.gps.min-valid-points=1",
                "app.gps.min-observation-duration=0s"
        );

        for (String invalidProperty : invalidProperties) {
            contextRunner
                    .withPropertyValues(invalidProperty)
                    .run(context -> assertThat(context).hasFailed());
        }
    }
}
