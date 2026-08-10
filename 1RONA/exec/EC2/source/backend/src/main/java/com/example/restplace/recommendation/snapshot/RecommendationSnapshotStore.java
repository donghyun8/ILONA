package com.example.restplace.recommendation.snapshot;

import com.example.restplace.recommendation.domain.DrivingRecommendationResult;
import org.springframework.stereotype.Component;

import java.util.Optional;
import java.util.concurrent.atomic.AtomicReference;

/**
 * 사전 계산된 추천 결과 스냅샷 1건을 보관한다.
 *
 * <p>GPS 버퍼와 같이 프로세스 메모리에만 존재하며 재시작하면 비어 있는 상태로 시작한다.
 * 단일 주행 세션 전제이므로 슬롯도 하나다.
 */
@Component
public class RecommendationSnapshotStore {

    private final AtomicReference<DrivingRecommendationResult> snapshot =
            new AtomicReference<>();

    public void store(DrivingRecommendationResult result) {
        snapshot.set(result);
    }

    public Optional<DrivingRecommendationResult> find() {
        return Optional.ofNullable(snapshot.get());
    }
}
