package com.example.restplace.gps.dto.request;

import com.fasterxml.jackson.annotation.JsonAlias;
import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.NotNull;

import java.math.BigDecimal;
import java.time.OffsetDateTime;

/**
 * 장치가 전송하는 GPS 좌표 1건.
 *
 * <p>{@code deviceRecordedAt}은 진단용 참고 값이며 주행 상태 계산에는 사용하지 않는다.
 * Jetson Orin처럼 RTC가 없는 장치는 부팅 후 NTP 동기화 전까지 절대 시각을 신뢰할 수 없으므로,
 * 좌표의 기준 시각은 서버 수신 시각으로 결정한다. 기존 클라이언트 호환을 위해
 * {@code recordedAt} 이름도 그대로 받는다.
 */
public record GpsLocationRequest(
        @NotNull(message = "위도는 필수입니다.")
        @DecimalMin(value = "-90.0", message = "위도는 -90.0 이상이어야 합니다.")
        @DecimalMax(value = "90.0", message = "위도는 90.0 이하여야 합니다.")
        BigDecimal latitude,

        @NotNull(message = "경도는 필수입니다.")
        @DecimalMin(value = "-180.0", message = "경도는 -180.0 이상이어야 합니다.")
        @DecimalMax(value = "180.0", message = "경도는 180.0 이하여야 합니다.")
        BigDecimal longitude,

        @JsonAlias("recordedAt")
        OffsetDateTime deviceRecordedAt,

        @DecimalMin(value = "0.0", message = "GPS 정확도 반경은 0 이상이어야 합니다.")
        BigDecimal accuracyMeters
) {
}
