package com.example.restplace.recommendation.domain;

import java.util.Objects;

/**
 * 공개 API가 반환하는 추천 결과와 그 신선도.
 *
 * @param result            추천 계산 결과
 * @param cached            사전 계산된 스냅샷을 그대로 반환했는지 여부
 * @param snapshotAgeMillis 계산 시각으로부터 경과한 시간(ms). 즉석 계산이면 0
 * @param stale             스냅샷이 허용 신선도를 넘었는지 여부
 */
public record RecommendationView(
        DrivingRecommendationResult result,
        boolean cached,
        long snapshotAgeMillis,
        boolean stale
) {

    public RecommendationView {
        Objects.requireNonNull(result, "result must not be null.");
        if (snapshotAgeMillis < 0L) {
            throw new IllegalArgumentException(
                    "snapshotAgeMillis must not be negative."
            );
        }
        if (!cached && (snapshotAgeMillis != 0L || stale)) {
            throw new IllegalArgumentException(
                    "a freshly computed view must not be aged or stale."
            );
        }
    }

    public static RecommendationView computed(
            DrivingRecommendationResult result
    ) {
        return new RecommendationView(result, false, 0L, false);
    }
}
