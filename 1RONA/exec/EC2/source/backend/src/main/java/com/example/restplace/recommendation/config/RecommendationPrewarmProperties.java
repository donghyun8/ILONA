package com.example.restplace.recommendation.config;

import jakarta.validation.constraints.NotNull;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;
import org.springframework.validation.annotation.Validated;

import java.time.Duration;

/**
 * 추천 결과 사전 계산(prewarm) 설정.
 *
 * <p>{@code interval}마다 백그라운드에서 추천을 계산해 스냅샷으로 보관하고, 공개 API는 그
 * 스냅샷만 읽는다. 외부 Routing 왕복이 조회 경로에서 빠지므로 GET 지연이 메모리 조회 수준으로
 * 줄어든다. 대신 응답은 최대 {@code interval}만큼 과거의 계산 결과다.
 *
 * <p>{@code interval}은 외부 Routing 호출량을 그대로 결정한다. 버퍼에 위치가 있는 동안
 * 계속 호출하므로 짧게 두면 사용량이 시간에 비례해 쌓인다(ADR-021).
 *
 * <p>{@code snapshotMaxAge}는 스냅샷을 신선한 값으로 볼 수 있는 상한이며, 이를 넘으면 응답의
 * {@code stale}이 참이 된다. 오래된 스냅샷도 동기 재계산 없이 그대로 반환한다. 외부 Routing이
 * 느려진 상황에서 조회까지 동시에 느려지는 것을 막는 것이 사전 계산의 목적이기 때문이다.
 *
 * <p>두 backoff는 사전 계산이 특정 오류로 실패했을 때 다음 계산을 미루는 시간이다.
 * 호출량 제한을 받은 뒤 같은 주기로 계속 호출하면 제한이 길어질 수 있고, 인증 실패는 설정을
 * 고치기 전까지 재시도가 무의미하다.
 */
@Validated
@ConfigurationProperties(prefix = "app.recommendation.prewarm")
public record RecommendationPrewarmProperties(
        @DefaultValue(DEFAULT_ENABLED)
        boolean enabled,

        @DefaultValue(DEFAULT_INTERVAL)
        @NotNull
        Duration interval,

        @DefaultValue(DEFAULT_SNAPSHOT_MAX_AGE)
        @NotNull
        Duration snapshotMaxAge,

        @DefaultValue(DEFAULT_RATE_LIMITED_BACKOFF)
        @NotNull
        Duration rateLimitedBackoff,

        @DefaultValue(DEFAULT_AUTH_FAILURE_BACKOFF)
        @NotNull
        Duration authFailureBackoff
) {

    public static final String DEFAULT_ENABLED = "true";
    public static final String DEFAULT_INTERVAL = "30s";
    public static final String DEFAULT_SNAPSHOT_MAX_AGE = "35s";
    public static final String DEFAULT_RATE_LIMITED_BACKOFF = "5m";
    public static final String DEFAULT_AUTH_FAILURE_BACKOFF = "30m";

    public RecommendationPrewarmProperties {
        requirePositive(interval, "interval");
        requirePositive(snapshotMaxAge, "snapshotMaxAge");
        requirePositive(rateLimitedBackoff, "rateLimitedBackoff");
        requirePositive(authFailureBackoff, "authFailureBackoff");
        if (snapshotMaxAge.compareTo(interval) < 0) {
            throw new IllegalArgumentException(
                    "snapshotMaxAge must not be shorter than interval."
            );
        }
        requireNotShorterThanInterval(
                rateLimitedBackoff,
                interval,
                "rateLimitedBackoff"
        );
        requireNotShorterThanInterval(
                authFailureBackoff,
                interval,
                "authFailureBackoff"
        );
    }

    private static void requirePositive(Duration value, String fieldName) {
        if (value == null || value.isNegative() || value.isZero()) {
            throw new IllegalArgumentException(
                    fieldName + " must be positive."
            );
        }
    }

    /**
     * 주기보다 짧은 backoff는 한 주기도 건너뛰지 못해 설정한 의미가 없다.
     */
    private static void requireNotShorterThanInterval(
            Duration value,
            Duration interval,
            String fieldName
    ) {
        if (value.compareTo(interval) < 0) {
            throw new IllegalArgumentException(
                    fieldName + " must not be shorter than interval."
            );
        }
    }
}
