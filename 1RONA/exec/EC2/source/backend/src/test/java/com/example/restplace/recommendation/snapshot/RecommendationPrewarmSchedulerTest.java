package com.example.restplace.recommendation.snapshot;

import com.example.restplace.recommendation.config.RecommendationPrewarmProperties;
import com.example.restplace.recommendation.domain.DrivingRecommendationResult;
import com.example.restplace.recommendation.domain.RecommendationStatus;
import com.example.restplace.recommendation.exception.RoutingFailureType;
import com.example.restplace.recommendation.exception.RoutingUnavailableException;
import com.example.restplace.recommendation.service.DrivingRecommendationService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class RecommendationPrewarmSchedulerTest {

    private static final Instant EARLIER =
            Instant.parse("2026-07-30T05:00:00Z");
    private static final Instant LATER =
            Instant.parse("2026-07-30T05:00:02Z");
    private static final Instant NOW =
            Instant.parse("2026-07-30T05:00:30Z");
    private static final Duration INTERVAL = Duration.ofSeconds(30);
    private static final Duration RATE_LIMITED_BACKOFF = Duration.ofMinutes(5);
    private static final Duration AUTH_FAILURE_BACKOFF = Duration.ofMinutes(30);

    private DrivingRecommendationService recommendationService;
    private RecommendationSnapshotStore store;
    private MutableClock clock;
    private RecommendationPrewarmScheduler scheduler;

    @BeforeEach
    void setUp() {
        recommendationService = mock(DrivingRecommendationService.class);
        store = new RecommendationSnapshotStore();
        clock = new MutableClock(NOW);
        scheduler = new RecommendationPrewarmScheduler(
                recommendationService,
                store,
                properties(),
                clock
        );
    }

    @Test
    void storesComputedResult() {
        DrivingRecommendationResult result = result(LATER);
        when(recommendationService.recommend()).thenReturn(result);

        scheduler.prewarm();

        assertThat(store.find()).contains(result);
    }

    @Test
    void keepsPreviousSnapshotWhenRoutingIsUnavailable() {
        DrivingRecommendationResult previous = result(EARLIER);
        store.store(previous);
        when(recommendationService.recommend())
                .thenThrow(routingFailure(RoutingFailureType.TEMPORARY));

        assertThatCode(scheduler::prewarm).doesNotThrowAnyException();

        assertThat(store.find()).contains(previous);
    }

    @Test
    void keepsPreviousSnapshotWhenComputationFailsUnexpectedly() {
        DrivingRecommendationResult previous = result(EARLIER);
        store.store(previous);
        when(recommendationService.recommend())
                .thenThrow(new IllegalStateException("boom"));

        assertThatCode(scheduler::prewarm).doesNotThrowAnyException();

        assertThat(store.find()).contains(previous);
    }

    @Test
    void leavesSnapshotEmptyWhenFirstComputationFails() {
        when(recommendationService.recommend())
                .thenThrow(routingFailure(RoutingFailureType.TEMPORARY));

        assertThatCode(scheduler::prewarm).doesNotThrowAnyException();

        assertThat(store.find()).isEmpty();
    }

    @Test
    void retriesTemporaryFailureOnTheNextTick() {
        when(recommendationService.recommend())
                .thenThrow(routingFailure(RoutingFailureType.TEMPORARY));

        scheduler.prewarm();
        clock.advance(INTERVAL);
        scheduler.prewarm();

        verify(recommendationService, times(2)).recommend();
    }

    @Test
    void suppressesCallsForTheBackoffAfterRateLimiting() {
        when(recommendationService.recommend())
                .thenThrow(routingFailure(RoutingFailureType.RATE_LIMITED));

        scheduler.prewarm();
        clock.advance(RATE_LIMITED_BACKOFF.minusSeconds(1));
        scheduler.prewarm();

        verify(recommendationService, times(1)).recommend();
    }

    @Test
    void resumesCallsOnceTheRateLimitBackoffHasPassed() {
        when(recommendationService.recommend())
                .thenThrow(routingFailure(RoutingFailureType.RATE_LIMITED));

        scheduler.prewarm();
        clock.advance(RATE_LIMITED_BACKOFF);
        scheduler.prewarm();

        verify(recommendationService, times(2)).recommend();
    }

    @Test
    void suppressesCallsLongerForAuthenticationFailure() {
        when(recommendationService.recommend())
                .thenThrow(
                        routingFailure(RoutingFailureType.AUTHENTICATION_FAILED)
                );

        scheduler.prewarm();
        clock.advance(RATE_LIMITED_BACKOFF);
        scheduler.prewarm();
        clock.advance(
                AUTH_FAILURE_BACKOFF.minus(RATE_LIMITED_BACKOFF)
        );
        scheduler.prewarm();

        verify(recommendationService, times(2)).recommend();
    }

    @Test
    void clearsSuppressionAfterASuccessfulComputation() {
        DrivingRecommendationResult result = result(LATER);
        when(recommendationService.recommend())
                .thenThrow(routingFailure(RoutingFailureType.RATE_LIMITED))
                .thenReturn(result);

        scheduler.prewarm();
        clock.advance(RATE_LIMITED_BACKOFF);
        scheduler.prewarm();
        clock.advance(INTERVAL);
        scheduler.prewarm();

        verify(recommendationService, times(3)).recommend();
        assertThat(store.find()).contains(result);
    }

    @Test
    void keepsPreviousSnapshotWhileSuppressed() {
        DrivingRecommendationResult previous = result(EARLIER);
        store.store(previous);
        when(recommendationService.recommend())
                .thenThrow(routingFailure(RoutingFailureType.RATE_LIMITED));

        scheduler.prewarm();
        clock.advance(INTERVAL);
        scheduler.prewarm();

        assertThat(store.find()).contains(previous);
    }

    @Test
    void doesNotCallRoutingWhileSuppressedEvenWithAnEmptySnapshot() {
        when(recommendationService.recommend())
                .thenThrow(routingFailure(RoutingFailureType.RATE_LIMITED));
        scheduler.prewarm();
        clock.advance(INTERVAL);

        scheduler.prewarm();

        assertThat(store.find()).isEmpty();
        verify(recommendationService, times(1)).recommend();
    }

    @Test
    void doesNotSuppressBeforeAnyFailure() {
        DrivingRecommendationResult result = result(LATER);
        when(recommendationService.recommend()).thenReturn(result);

        scheduler.prewarm();
        scheduler.prewarm();

        verify(recommendationService, times(2)).recommend();
    }

    private RoutingUnavailableException routingFailure(
            RoutingFailureType failureType
    ) {
        return new RoutingUnavailableException(failureType);
    }

    private RecommendationPrewarmProperties properties() {
        return new RecommendationPrewarmProperties(
                true,
                INTERVAL,
                Duration.ofSeconds(35),
                RATE_LIMITED_BACKOFF,
                AUTH_FAILURE_BACKOFF
        );
    }

    private DrivingRecommendationResult result(Instant generatedAt) {
        return new DrivingRecommendationResult(
                RecommendationStatus.NO_CANDIDATES,
                generatedAt,
                false,
                false,
                0,
                0,
                0,
                0,
                0,
                List.of()
        );
    }

    /**
     * backoff 경과를 시험하기 위해 시각을 앞으로 옮길 수 있는 테스트용 Clock.
     */
    private static final class MutableClock extends Clock {

        private Instant instant;

        private MutableClock(Instant instant) {
            this.instant = instant;
        }

        private void advance(Duration duration) {
            instant = instant.plus(duration);
        }

        @Override
        public Instant instant() {
            return instant;
        }

        @Override
        public ZoneId getZone() {
            return ZoneOffset.UTC;
        }

        @Override
        public Clock withZone(ZoneId zone) {
            return this;
        }
    }
}
