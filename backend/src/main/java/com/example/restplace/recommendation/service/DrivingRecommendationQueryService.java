package com.example.restplace.recommendation.service;

import com.example.restplace.gps.service.DrivingStateService;
import com.example.restplace.recommendation.candidate.policy.DirectionPolicy;
import com.example.restplace.recommendation.config.RecommendationPrewarmProperties;
import com.example.restplace.recommendation.domain.DrivingRecommendationResult;
import com.example.restplace.recommendation.domain.RecommendationStatus;
import com.example.restplace.recommendation.domain.RecommendationView;
import com.example.restplace.recommendation.snapshot.RecommendationSnapshotStore;
import org.springframework.stereotype.Service;

import java.time.Clock;
import java.time.Duration;
import java.util.Optional;

/**
 * 공개 추천 API의 조회 경로.
 *
 * <p>사전 계산이 켜져 있으면 스냅샷만 읽으므로 외부 Routing 왕복이 조회 지연에 포함되지 않는다.
 * 신선도 상한을 넘긴 스냅샷은 동기 재계산 없이 {@code stale}로 표시해 그대로 반환한다.
 *
 * <p>예외는 스냅샷을 그대로 쓰면 지금보다 나쁜 답이 되는 두 경우다. 이때는 동기로 계산하고
 * 그 결과를 스냅샷에 채운다.
 *
 * <ul>
 *   <li>스냅샷이 아직 없거나 {@code NO_LOCATION}일 때. 위치 없음은 캐시할 가치가 없고,
 *   이 예외가 없으면 주행을 시작한 뒤 최대 한 주기 동안 위치가 있는데도 위치 없음을 반환한다.
 *   버퍼가 비어 있으면 이 계산도 외부 호출 없이 끝나므로 정차 중 조회 비용은 늘지 않는다.</li>
 *   <li>스냅샷은 방향 없이 계산됐는데 지금은 방향을 쓸 수 있을 때. 좌표가 5개와 4초를 채우기
 *   전에 계산된 스냅샷은 진행 방향을 반영하지 않아 반대 차로 장소가 섞일 수 있다. 이 예외가
 *   없으면 그 결과가 최대 한 주기 동안 그대로 나간다.</li>
 * </ul>
 *
 * <p>두 예외 모두 주행 시작 시점에 최대 1회씩만 발생한다. 계산 결과를 스냅샷에 채우므로
 * 이어지는 조회는 다시 스냅샷을 읽는다.
 */
@Service
public class DrivingRecommendationQueryService {

    private final DrivingRecommendationService recommendationService;
    private final DrivingStateService drivingStateService;
    private final DirectionPolicy directionPolicy;
    private final RecommendationSnapshotStore store;
    private final RecommendationPrewarmProperties properties;
    private final Clock clock;

    public DrivingRecommendationQueryService(
            DrivingRecommendationService recommendationService,
            DrivingStateService drivingStateService,
            DirectionPolicy directionPolicy,
            RecommendationSnapshotStore store,
            RecommendationPrewarmProperties properties,
            Clock clock
    ) {
        this.recommendationService = recommendationService;
        this.drivingStateService = drivingStateService;
        this.directionPolicy = directionPolicy;
        this.store = store;
        this.properties = properties;
        this.clock = clock;
    }

    public RecommendationView currentView() {
        if (!properties.enabled()) {
            return RecommendationView.computed(recommendationService.recommend());
        }

        Optional<DrivingRecommendationResult> snapshot = store.find();
        if (snapshot.isEmpty() || isUnusable(snapshot.get())) {
            return RecommendationView.computed(computeAndStore());
        }

        DrivingRecommendationResult result = snapshot.get();
        long ageMillis = ageMillis(result);
        return new RecommendationView(
                result,
                true,
                ageMillis,
                ageMillis > properties.snapshotMaxAge().toMillis()
        );
    }

    private boolean isUnusable(DrivingRecommendationResult result) {
        if (result.status() == RecommendationStatus.NO_LOCATION) {
            return true;
        }
        return !result.directionContextAvailable() && directionAvailableNow();
    }

    /**
     * 지금 주행 문맥으로 방향 점수를 쓸 수 있는지 본다. GPS 버퍼만 읽으므로 외부 호출이 없다.
     */
    private boolean directionAvailableNow() {
        return directionPolicy.isDirectionApplicable(
                drivingStateService.currentContext()
        );
    }

    private DrivingRecommendationResult computeAndStore() {
        DrivingRecommendationResult result = recommendationService.recommend();
        store.store(result);
        return result;
    }

    private long ageMillis(DrivingRecommendationResult result) {
        long millis = Duration.between(result.generatedAt(), clock.instant())
                .toMillis();
        return Math.max(0L, millis);
    }
}
