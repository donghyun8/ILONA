package com.example.restplace.recommendation.snapshot;

import com.example.restplace.recommendation.config.RecommendationPrewarmProperties;
import com.example.restplace.recommendation.domain.DrivingRecommendationResult;
import com.example.restplace.recommendation.exception.RoutingFailureType;
import com.example.restplace.recommendation.exception.RoutingUnavailableException;
import com.example.restplace.recommendation.service.DrivingRecommendationService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;

/**
 * 고정 주기로 추천을 미리 계산해 스냅샷에 보관한다.
 *
 * <p>계산이 실패하면 스냅샷을 덮어쓰지 않고 직전 값을 남긴다. 외부 Routing 일시 장애가
 * 조회 결과를 즉시 비우지 않도록 하는 것이 목적이며, 오래된 스냅샷은 조회 시점에
 * {@code stale}로 구분된다.
 *
 * <p>호출량 제한과 인증 실패는 같은 주기로 재시도하면 상황을 악화시킨다. 두 경우에는
 * 설정된 backoff 동안 계산을 건너뛴다. 그 외 실패는 다음 주기에 그대로 재시도한다.
 *
 * <p>GPS 버퍼가 비어 있으면 추천 서비스가 외부 호출 없이 {@code NO_LOCATION}을 반환하므로
 * 주행하지 않는 동안 불필요한 Routing 호출은 발생하지 않는다.
 */
@Component
@ConditionalOnProperty(
        prefix = "app.recommendation.prewarm",
        name = "enabled",
        matchIfMissing = true
)
public class RecommendationPrewarmScheduler {

    private static final Logger LOGGER = LoggerFactory.getLogger(
            RecommendationPrewarmScheduler.class
    );

    private final DrivingRecommendationService recommendationService;
    private final RecommendationSnapshotStore store;
    private final RecommendationPrewarmProperties properties;
    private final Clock clock;

    /**
     * 이 시각까지 계산을 건너뛴다. {@code null}이면 억제 중이 아니다.
     *
     * <p>기본 scheduler는 단일 스레드지만 pool 설정 변경에 영향받지 않도록 volatile로 둔다.
     */
    private volatile Instant suppressedUntil;

    public RecommendationPrewarmScheduler(
            DrivingRecommendationService recommendationService,
            RecommendationSnapshotStore store,
            RecommendationPrewarmProperties properties,
            Clock clock
    ) {
        this.recommendationService = recommendationService;
        this.store = store;
        this.properties = properties;
        this.clock = clock;
    }

    @Scheduled(
            fixedDelayString = "${app.recommendation.prewarm.interval:"
                    + RecommendationPrewarmProperties.DEFAULT_INTERVAL + "}"
    )
    public void prewarm() {
        Instant now = clock.instant();
        if (suppressed(now)) {
            LOGGER.debug(
                    "Recommendation prewarm suppressed until {}",
                    suppressedUntil
            );
            return;
        }

        try {
            DrivingRecommendationResult result = recommendationService.recommend();
            store.store(result);
            suppressedUntil = null;
            LOGGER.debug(
                    "Recommendation snapshot refreshed: status={}, count={}",
                    result.status(),
                    result.recommendations().size()
            );
        } catch (RoutingUnavailableException exception) {
            handleRoutingFailure(exception.failureType(), now);
        } catch (RuntimeException exception) {
            LOGGER.warn(
                    "Recommendation prewarm failed: previous snapshot kept",
                    exception
            );
        }
    }

    private boolean suppressed(Instant now) {
        Instant until = suppressedUntil;
        return until != null && now.isBefore(until);
    }

    private void handleRoutingFailure(
            RoutingFailureType failureType,
            Instant now
    ) {
        Duration backoff = backoffFor(failureType);
        if (backoff == null) {
            LOGGER.warn(
                    "Recommendation prewarm skipped: routing unavailable "
                            + "(failureType={}), previous snapshot kept",
                    failureType
            );
            return;
        }

        suppressedUntil = now.plus(backoff);
        LOGGER.warn(
                "Recommendation prewarm suppressed for {}s: failureType={}, "
                        + "previous snapshot kept, resumes at {}",
                backoff.toSeconds(),
                failureType,
                suppressedUntil
        );
    }

    private Duration backoffFor(RoutingFailureType failureType) {
        return switch (failureType) {
            case RATE_LIMITED -> properties.rateLimitedBackoff();
            case AUTHENTICATION_FAILED -> properties.authFailureBackoff();
            case TEMPORARY -> null;
        };
    }
}
