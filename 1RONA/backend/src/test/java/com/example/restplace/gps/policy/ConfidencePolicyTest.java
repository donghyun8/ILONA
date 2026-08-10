package com.example.restplace.gps.policy;

import com.example.restplace.gps.config.GpsProperties;
import com.example.restplace.gps.support.GpsPropertiesTestFixture;
import org.junit.jupiter.api.Test;

import java.time.Duration;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;

class ConfidencePolicyTest {

    private final ConfidencePolicy policy = new ConfidencePolicy(properties());

    @Test
    void completeFreshConsistentDataHasHighConfidenceWithinRange() {
        double confidence = policy.calculate(
                5, 4, 4, Duration.ZERO, false, 40.0, 90.0,
                List.of(90.0, 91.0, 89.0)
        );

        assertThat(confidence).isBetween(0.0, 1.0);
        assertThat(confidence).isGreaterThan(0.9);
    }

    @Test
    void invalidSegmentsReduceConfidence() {
        double healthy = policy.calculate(
                5, 4, 4, Duration.ZERO, false, 40.0, 90.0,
                List.of(90.0, 90.0)
        );
        double degraded = policy.calculate(
                5, 8, 2, Duration.ZERO, false, 40.0, 90.0,
                List.of(90.0, 90.0)
        );

        assertThat(degraded).isLessThan(healthy);
    }

    @Test
    void olderLatestPointReducesConfidence() {
        double fresh = policy.calculate(
                5, 4, 4, Duration.ZERO, false, 40.0, 90.0, List.of(90.0)
        );
        double old = policy.calculate(
                5, 4, 4, Duration.ofSeconds(14), false, 40.0, 90.0,
                List.of(90.0)
        );

        assertThat(old).isLessThan(fresh);
        assertThat(old).isBetween(0.0, 1.0);
    }

    @Test
    void stationaryConsistencyUsesDistanceThreshold() {
        double stable = policy.calculate(
                5, 4, 4, Duration.ZERO, true, 0.0, null, List.of()
        );
        double noisy = policy.calculate(
                5, 4, 4, Duration.ZERO, true, 4.9, null, List.of()
        );

        assertThat(noisy).isLessThan(stable);
    }

    @Test
    void movingWithoutRepresentativeBearingHasZeroDirectionConsistency() {
        double withBearing = policy.calculate(
                5, 4, 4, Duration.ZERO, false, 40.0, 90.0,
                List.of(90.0, 90.0)
        );
        double withoutBearing = policy.calculate(
                5, 4, 4, Duration.ZERO, false, 8.0, null,
                List.of(90.0, 90.0)
        );

        assertThat(withoutBearing).isBetween(0.0, 1.0);
        assertThat(withoutBearing).isEqualTo(withBearing - 0.15);
    }

    private GpsProperties properties() {
        return GpsPropertiesTestFixture.defaultProperties();
    }
}
