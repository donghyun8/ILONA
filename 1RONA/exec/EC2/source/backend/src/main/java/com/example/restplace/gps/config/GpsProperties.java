package com.example.restplace.gps.config;

import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.Positive;
import jakarta.validation.constraints.PositiveOrZero;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.ConstructorBinding;
import org.springframework.boot.context.properties.bind.DefaultValue;
import org.springframework.validation.annotation.Validated;

import java.time.Duration;

@Validated
@ConfigurationProperties(prefix = "app.gps")
public record GpsProperties(
        @Min(value = 1, message = "GPS 버퍼 크기는 1 이상이어야 합니다.")
        @DefaultValue(DEFAULT_BUFFER_SIZE)
        int bufferSize,

        @DefaultValue(DEFAULT_MAX_AGE)
        Duration maxAge,

        @Positive(message = "GPS 최대 허용 정확도는 0보다 커야 합니다.")
        @DefaultValue(DEFAULT_MAX_ACCURACY_METERS)
        double maxAccuracyMeters,

        @Positive(message = "GPS 최대 속도는 0보다 커야 합니다.")
        @DefaultValue(DEFAULT_MAX_SPEED_METERS_PER_SECOND)
        double maxSpeedMetersPerSecond,

        @PositiveOrZero(message = "GPS bearing 최소 변위는 0 이상이어야 합니다.")
        @DefaultValue(DEFAULT_MIN_BEARING_DISPLACEMENT_METERS)
        double minBearingDisplacementMeters,

        @DefaultValue(DEFAULT_MAX_SEGMENT_DURATION)
        Duration maxSegmentDuration,

        @PositiveOrZero(message = "정차 속도 임계값은 0 이상이어야 합니다.")
        @DefaultValue(DEFAULT_STATIONARY_SPEED_THRESHOLD_MPS)
        double stationarySpeedThresholdMetersPerSecond,

        @PositiveOrZero(message = "정차 거리 임계값은 0 이상이어야 합니다.")
        @DefaultValue(DEFAULT_STATIONARY_DISTANCE_THRESHOLD_METERS)
        double stationaryDistanceThresholdMeters,

        @Min(value = 2, message = "GPS 최소 유효 좌표 수는 2 이상이어야 합니다.")
        @DefaultValue(DEFAULT_MIN_VALID_POINTS)
        int minValidPoints,

        @DefaultValue(DEFAULT_MIN_OBSERVATION_DURATION)
        Duration minObservationDuration
) {

    public static final String DEFAULT_BUFFER_SIZE = "15";
    public static final String DEFAULT_MAX_AGE = "15s";
    public static final String DEFAULT_MAX_ACCURACY_METERS = "50.0";
    public static final String DEFAULT_MAX_SPEED_METERS_PER_SECOND = "55.5556";
    public static final String DEFAULT_MIN_BEARING_DISPLACEMENT_METERS = "20.0";
    public static final String DEFAULT_MAX_SEGMENT_DURATION = "10s";
    public static final String DEFAULT_STATIONARY_SPEED_THRESHOLD_MPS = "1.0";
    public static final String DEFAULT_STATIONARY_DISTANCE_THRESHOLD_METERS = "5.0";
    public static final String DEFAULT_MIN_VALID_POINTS = "5";
    public static final String DEFAULT_MIN_OBSERVATION_DURATION = "4s";

    @ConstructorBinding
    public GpsProperties {
    }

    @AssertTrue(message = "GPS 최대 보관 시간은 0초보다 커야 합니다.")
    public boolean isMaxAgePositive() {
        return maxAge != null && !maxAge.isZero() && !maxAge.isNegative();
    }

    @AssertTrue(message = "GPS 최대 구간 시간은 0초보다 커야 합니다.")
    public boolean isMaxSegmentDurationPositive() {
        return maxSegmentDuration != null
                && !maxSegmentDuration.isZero()
                && !maxSegmentDuration.isNegative();
    }

    @AssertTrue(message = "GPS 최소 관찰 시간은 0초보다 커야 합니다.")
    public boolean isMinObservationDurationPositive() {
        return minObservationDuration != null
                && !minObservationDuration.isZero()
                && !minObservationDuration.isNegative();
    }
}
