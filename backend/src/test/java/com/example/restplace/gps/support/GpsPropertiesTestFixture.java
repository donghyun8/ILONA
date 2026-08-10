package com.example.restplace.gps.support;

import com.example.restplace.gps.config.GpsProperties;
import org.springframework.boot.convert.DurationStyle;

import java.time.Duration;

public final class GpsPropertiesTestFixture {

    private GpsPropertiesTestFixture() {
    }

    public static GpsProperties defaultProperties() {
        return builder().build();
    }

    public static Builder builder() {
        return new Builder();
    }

    public static final class Builder {

        private int bufferSize = integer(GpsProperties.DEFAULT_BUFFER_SIZE);
        private Duration maxAge = duration(GpsProperties.DEFAULT_MAX_AGE);
        private double maxAccuracyMeters =
                decimal(GpsProperties.DEFAULT_MAX_ACCURACY_METERS);
        private double maxSpeedMetersPerSecond =
                decimal(GpsProperties.DEFAULT_MAX_SPEED_METERS_PER_SECOND);
        private double minBearingDisplacementMeters =
                decimal(GpsProperties.DEFAULT_MIN_BEARING_DISPLACEMENT_METERS);
        private Duration maxSegmentDuration =
                duration(GpsProperties.DEFAULT_MAX_SEGMENT_DURATION);
        private double stationarySpeedThresholdMetersPerSecond =
                decimal(GpsProperties.DEFAULT_STATIONARY_SPEED_THRESHOLD_MPS);
        private double stationaryDistanceThresholdMeters =
                decimal(GpsProperties.DEFAULT_STATIONARY_DISTANCE_THRESHOLD_METERS);
        private int minValidPoints =
                integer(GpsProperties.DEFAULT_MIN_VALID_POINTS);
        private Duration minObservationDuration =
                duration(GpsProperties.DEFAULT_MIN_OBSERVATION_DURATION);

        public Builder bufferSize(int value) {
            this.bufferSize = value;
            return this;
        }

        public Builder maxAge(Duration value) {
            this.maxAge = value;
            return this;
        }

        public Builder maxAccuracyMeters(double value) {
            this.maxAccuracyMeters = value;
            return this;
        }

        public Builder maxSpeedMetersPerSecond(double value) {
            this.maxSpeedMetersPerSecond = value;
            return this;
        }

        public Builder minBearingDisplacementMeters(double value) {
            this.minBearingDisplacementMeters = value;
            return this;
        }

        public Builder maxSegmentDuration(Duration value) {
            this.maxSegmentDuration = value;
            return this;
        }

        public Builder stationarySpeedThresholdMetersPerSecond(double value) {
            this.stationarySpeedThresholdMetersPerSecond = value;
            return this;
        }

        public Builder stationaryDistanceThresholdMeters(double value) {
            this.stationaryDistanceThresholdMeters = value;
            return this;
        }

        public Builder minValidPoints(int value) {
            this.minValidPoints = value;
            return this;
        }

        public Builder minObservationDuration(Duration value) {
            this.minObservationDuration = value;
            return this;
        }

        public GpsProperties build() {
            return new GpsProperties(
                    bufferSize,
                    maxAge,
                    maxAccuracyMeters,
                    maxSpeedMetersPerSecond,
                    minBearingDisplacementMeters,
                    maxSegmentDuration,
                    stationarySpeedThresholdMetersPerSecond,
                    stationaryDistanceThresholdMeters,
                    minValidPoints,
                    minObservationDuration
            );
        }
    }

    private static int integer(String value) {
        return Integer.parseInt(value);
    }

    private static double decimal(String value) {
        return Double.parseDouble(value);
    }

    static Duration parseDuration(String value) {
        return DurationStyle.detectAndParse(value);
    }

    private static Duration duration(String value) {
        return parseDuration(value);
    }
}
