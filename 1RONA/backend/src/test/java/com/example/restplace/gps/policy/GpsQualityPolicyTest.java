package com.example.restplace.gps.policy;

import com.example.restplace.gps.config.GpsProperties;
import com.example.restplace.gps.domain.GpsLocation;
import com.example.restplace.gps.support.GpsPropertiesTestFixture;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.Duration;
import java.time.Instant;

import static org.assertj.core.api.Assertions.assertThat;

class GpsQualityPolicyTest {

    private final GpsQualityPolicy policy = new GpsQualityPolicy(properties());

    @Test
    void acceptsLocationWhenAccuracyIsUnknown() {
        assertThat(policy.isUsable(location(null))).isTrue();
    }

    @Test
    void acceptsAccuracyAtConfiguredBoundary() {
        assertThat(policy.isUsable(location(new BigDecimal("50.0")))).isTrue();
    }

    @Test
    void rejectsAccuracyAboveConfiguredBoundary() {
        assertThat(policy.isUsable(location(new BigDecimal("50.001")))).isFalse();
    }

    private GpsLocation location(BigDecimal accuracyMeters) {
        return new GpsLocation(
                new BigDecimal("37.5665"),
                new BigDecimal("126.9780"),
                Instant.EPOCH,
                accuracyMeters
        );
    }

    private GpsProperties properties() {
        return GpsPropertiesTestFixture.defaultProperties();
    }
}
