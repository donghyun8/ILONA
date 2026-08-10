package com.example.restplace.gps.policy;

import com.example.restplace.gps.config.GpsProperties;
import com.example.restplace.gps.support.GpsPropertiesTestFixture;
import org.junit.jupiter.api.Test;

import java.time.Duration;

import static org.assertj.core.api.Assertions.assertThat;

class StationaryPolicyTest {

    private final StationaryPolicy policy = new StationaryPolicy(properties());

    @Test
    void stationaryRequiresEnoughPointsAndObservationTime() {
        assertThat(policy.isStationary(0.0, 0.0, 4.0, 4)).isFalse();
        assertThat(policy.isStationary(0.0, 0.0, 3.9, 5)).isFalse();
    }

    @Test
    void lowSpeedAndShortDistanceAreStationary() {
        assertThat(policy.isStationary(0.5, 2.0, 4.0, 5)).isTrue();
    }

    @Test
    void speedAtOrAboveThresholdIsMoving() {
        assertThat(policy.isStationary(1.0, 2.0, 4.0, 5)).isFalse();
        assertThat(policy.isStationary(1.1, 2.0, 4.0, 5)).isFalse();
    }

    @Test
    void distanceAtOrAboveThresholdIsMoving() {
        assertThat(policy.isStationary(0.5, 5.0, 4.0, 5)).isFalse();
        assertThat(policy.isStationary(0.5, 6.0, 4.0, 5)).isFalse();
    }

    private GpsProperties properties() {
        return GpsPropertiesTestFixture.defaultProperties();
    }
}
