package com.example.restplace.gps.support;

import org.junit.jupiter.api.Test;

import java.time.Duration;

import static org.assertj.core.api.Assertions.assertThat;

class GpsPropertiesTestFixtureTest {

    @Test
    void defaultFixtureTracksProductionDefaults() {
        var properties = GpsPropertiesTestFixture.defaultProperties();

        assertThat(properties.bufferSize()).isEqualTo(15);
        assertThat(properties.maxAge()).isEqualTo(Duration.ofSeconds(15));
        assertThat(properties.maxAccuracyMeters()).isEqualTo(50.0);
        assertThat(properties.maxSpeedMetersPerSecond()).isEqualTo(55.5556);
        assertThat(properties.minBearingDisplacementMeters()).isEqualTo(20.0);
        assertThat(properties.minValidPoints()).isEqualTo(5);
        assertThat(properties.minObservationDuration()).isEqualTo(
                Duration.ofSeconds(4)
        );
    }

    @Test
    void builderOverridesAllSettings() {
        var properties = GpsPropertiesTestFixture.builder()
                .bufferSize(9)
                .maxAge(Duration.ofSeconds(12))
                .maxAccuracyMeters(25.0)
                .maxSpeedMetersPerSecond(40.0)
                .minBearingDisplacementMeters(18.0)
                .maxSegmentDuration(Duration.ofSeconds(8))
                .stationarySpeedThresholdMetersPerSecond(0.7)
                .stationaryDistanceThresholdMeters(4.0)
                .minValidPoints(6)
                .minObservationDuration(Duration.ofSeconds(5))
                .build();

        assertThat(properties.bufferSize()).isEqualTo(9);
        assertThat(properties.maxAge()).isEqualTo(Duration.ofSeconds(12));
        assertThat(properties.maxAccuracyMeters()).isEqualTo(25.0);
        assertThat(properties.maxSpeedMetersPerSecond()).isEqualTo(40.0);
        assertThat(properties.minBearingDisplacementMeters()).isEqualTo(18.0);
        assertThat(properties.maxSegmentDuration()).isEqualTo(Duration.ofSeconds(8));
        assertThat(properties.stationarySpeedThresholdMetersPerSecond())
                .isEqualTo(0.7);
        assertThat(properties.stationaryDistanceThresholdMeters()).isEqualTo(4.0);
        assertThat(properties.minValidPoints()).isEqualTo(6);
        assertThat(properties.minObservationDuration()).isEqualTo(
                Duration.ofSeconds(5)
        );
    }

    @Test
    void durationParserSupportsSpringBootDurationStyles() {
        assertThat(GpsPropertiesTestFixture.parseDuration("15s"))
                .isEqualTo(Duration.ofSeconds(15));
        assertThat(GpsPropertiesTestFixture.parseDuration("1500ms"))
                .isEqualTo(Duration.ofMillis(1_500));
        assertThat(GpsPropertiesTestFixture.parseDuration("2m"))
                .isEqualTo(Duration.ofMinutes(2));
        assertThat(GpsPropertiesTestFixture.parseDuration("PT15S"))
                .isEqualTo(Duration.ofSeconds(15));
    }
}
