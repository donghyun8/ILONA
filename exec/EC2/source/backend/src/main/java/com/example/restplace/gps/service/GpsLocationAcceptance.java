package com.example.restplace.gps.service;

import java.time.Instant;

/**
 * 좌표 1건 수신 결과.
 *
 * @param bufferedLocationCount   수신 후 버퍼에 남은 좌표 수
 * @param receivedAt              서버가 부여한 기준 시각
 * @param deviceClockSkewSeconds  장치 시각 - 서버 시각. 장치가 시각을 보내지 않으면 {@code null}
 */
public record GpsLocationAcceptance(
        int bufferedLocationCount,
        Instant receivedAt,
        Double deviceClockSkewSeconds
) {
}
