package com.example.restplace.recommendation.service;

import com.example.restplace.gps.domain.CurrentDrivingContext;
import com.example.restplace.gps.domain.DrivingState;
import com.example.restplace.gps.domain.DrivingStateUnavailableReason;
import com.example.restplace.gps.service.DrivingStateService;
import com.example.restplace.recommendation.candidate.policy.DirectionPolicy;
import com.example.restplace.recommendation.config.RecommendationPrewarmProperties;
import com.example.restplace.recommendation.domain.DrivingRecommendationResult;
import com.example.restplace.recommendation.domain.RecommendationStatus;
import com.example.restplace.recommendation.domain.RecommendationView;
import com.example.restplace.recommendation.snapshot.RecommendationSnapshotStore;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class DrivingRecommendationQueryServiceTest {

    private static final Instant NOW = Instant.parse("2026-07-30T05:00:10Z");
    private static final Duration INTERVAL = Duration.ofSeconds(2);
    private static final Duration SNAPSHOT_MAX_AGE = Duration.ofSeconds(10);
    private static final Duration RATE_LIMITED_BACKOFF = Duration.ofMinutes(5);
    private static final Duration AUTH_FAILURE_BACKOFF = Duration.ofMinutes(30);

    private static final CurrentDrivingContext CONTEXT = collectingContext();

    private DrivingRecommendationService recommendationService;
    private DrivingStateService drivingStateService;
    private DirectionPolicy directionPolicy;
    private RecommendationSnapshotStore store;

    @BeforeEach
    void setUp() {
        recommendationService = mock(DrivingRecommendationService.class);
        drivingStateService = mock(DrivingStateService.class);
        directionPolicy = mock(DirectionPolicy.class);
        store = new RecommendationSnapshotStore();
        when(drivingStateService.currentContext()).thenReturn(CONTEXT);
        when(directionPolicy.isDirectionApplicable(CONTEXT)).thenReturn(false);
    }

    @Test
    void servesFreshSnapshotWithoutRecomputing() {
        store.store(result(NOW.minusSeconds(1)));

        RecommendationView view = queryService(true).currentView();

        assertThat(view.cached()).isTrue();
        assertThat(view.stale()).isFalse();
        assertThat(view.snapshotAgeMillis()).isEqualTo(1_000L);
        verify(recommendationService, never()).recommend();
    }

    @Test
    void computesOnceWhenSnapshotIsMissingAndStoresIt() {
        DrivingRecommendationResult computed = result(NOW);
        when(recommendationService.recommend()).thenReturn(computed);

        DrivingRecommendationQueryService queryService = queryService(true);
        RecommendationView first = queryService.currentView();
        RecommendationView second = queryService.currentView();

        assertThat(first.cached()).isFalse();
        assertThat(first.snapshotAgeMillis()).isZero();
        assertThat(second.cached()).isTrue();
        assertThat(store.find()).contains(computed);
        verify(recommendationService, times(1)).recommend();
    }

    @Test
    void servesStaleSnapshotWithoutBlockingOnRecomputation() {
        store.store(result(NOW.minus(SNAPSHOT_MAX_AGE).minusMillis(1)));

        RecommendationView view = queryService(true).currentView();

        assertThat(view.cached()).isTrue();
        assertThat(view.stale()).isTrue();
        assertThat(view.snapshotAgeMillis())
                .isEqualTo(SNAPSHOT_MAX_AGE.toMillis() + 1L);
        verify(recommendationService, never()).recommend();
    }

    @Test
    void snapshotExactlyAtMaxAgeIsNotStale() {
        store.store(result(NOW.minus(SNAPSHOT_MAX_AGE)));

        RecommendationView view = queryService(true).currentView();

        assertThat(view.stale()).isFalse();
    }

    @Test
    void disabledPrewarmComputesOnEveryRequestAndIgnoresSnapshot() {
        store.store(result(NOW.minusSeconds(1)));
        DrivingRecommendationResult computed = result(NOW);
        when(recommendationService.recommend()).thenReturn(computed);

        RecommendationView view = queryService(false).currentView();

        assertThat(view.cached()).isFalse();
        assertThat(view.result()).isEqualTo(computed);
        verify(recommendationService, times(1)).recommend();
    }

    @Test
    void recomputesWhenSnapshotHasNoLocationSoDrivingStartIsNotDelayed() {
        store.store(result(NOW.minusSeconds(1), RecommendationStatus.NO_LOCATION));
        DrivingRecommendationResult computed = result(NOW);
        when(recommendationService.recommend()).thenReturn(computed);

        RecommendationView view = queryService(true).currentView();

        assertThat(view.cached()).isFalse();
        assertThat(view.result()).isEqualTo(computed);
        assertThat(store.find()).contains(computed);
        verify(recommendationService, times(1)).recommend();
    }

    @Test
    void recomputesWhenSnapshotHasNoDirectionButDirectionIsNowAvailable() {
        store.store(result(NOW.minusSeconds(1), RecommendationStatus.NO_CANDIDATES, false));
        when(directionPolicy.isDirectionApplicable(CONTEXT)).thenReturn(true);
        DrivingRecommendationResult computed =
                result(NOW, RecommendationStatus.NO_CANDIDATES, true);
        when(recommendationService.recommend()).thenReturn(computed);

        RecommendationView view = queryService(true).currentView();

        assertThat(view.cached()).isFalse();
        assertThat(view.result()).isEqualTo(computed);
        assertThat(store.find()).contains(computed);
        verify(recommendationService, times(1)).recommend();
    }

    @Test
    void servesDirectionAwareSnapshotWithoutRecomputing() {
        store.store(result(NOW.minusSeconds(1), RecommendationStatus.NO_CANDIDATES, true));
        when(directionPolicy.isDirectionApplicable(CONTEXT)).thenReturn(true);

        RecommendationView view = queryService(true).currentView();

        assertThat(view.cached()).isTrue();
        verify(recommendationService, never()).recommend();
    }

    @Test
    void keepsDirectionlessSnapshotWhileDirectionIsStillUnavailable() {
        store.store(result(NOW.minusSeconds(1), RecommendationStatus.NO_CANDIDATES, false));

        RecommendationView view = queryService(true).currentView();

        assertThat(view.cached()).isTrue();
        verify(recommendationService, never()).recommend();
    }

    private DrivingRecommendationQueryService queryService(boolean enabled) {
        return new DrivingRecommendationQueryService(
                recommendationService,
                drivingStateService,
                directionPolicy,
                store,
                new RecommendationPrewarmProperties(
                        enabled,
                        INTERVAL,
                        SNAPSHOT_MAX_AGE,
                        RATE_LIMITED_BACKOFF,
                        AUTH_FAILURE_BACKOFF
                ),
                Clock.fixed(NOW, ZoneOffset.UTC)
        );
    }

    /**
     * 방향 사용 가능 여부는 {@link DirectionPolicy} 스텁으로 정하므로 내용은 중요하지 않다.
     */
    private static CurrentDrivingContext collectingContext() {
        return new CurrentDrivingContext(
                null,
                DrivingState.collecting(
                        DrivingStateUnavailableReason.NO_RECENT_POINTS,
                        new DrivingState.Counts(0, 0, 5, 0, 0, 0, 0, 0),
                        0.0,
                        4.0,
                        null
                )
        );
    }

    private DrivingRecommendationResult result(Instant generatedAt) {
        return result(generatedAt, RecommendationStatus.NO_CANDIDATES);
    }

    private DrivingRecommendationResult result(
            Instant generatedAt,
            RecommendationStatus status
    ) {
        return result(generatedAt, status, false);
    }

    private DrivingRecommendationResult result(
            Instant generatedAt,
            RecommendationStatus status,
            boolean directionContextAvailable
    ) {
        return new DrivingRecommendationResult(
                status,
                generatedAt,
                directionContextAvailable,
                false,
                0,
                0,
                0,
                0,
                0,
                List.of()
        );
    }
}
