package com.example.restplace.recommendation.service;

import com.example.restplace.gps.domain.CurrentDrivingContext;
import com.example.restplace.gps.service.DrivingStateService;
import com.example.restplace.recommendation.candidate.domain.CandidateSelectionResult;
import com.example.restplace.recommendation.candidate.domain.CandidateSelectionStatus;
import com.example.restplace.recommendation.candidate.domain.DirectionBand;
import com.example.restplace.recommendation.candidate.service.CandidateSelectionService;
import com.example.restplace.recommendation.config.RecommendationProperties;
import com.example.restplace.recommendation.domain.DrivingRecommendationResult;
import com.example.restplace.recommendation.domain.RecommendationStatus;
import com.example.restplace.recommendation.domain.RecommendedPlace;
import com.example.restplace.recommendation.exception.RoutingFailureType;
import com.example.restplace.recommendation.exception.RoutingUnavailableException;
import com.example.restplace.routing.adapter.kakao.exception.KakaoRoutingErrorType;
import com.example.restplace.routing.adapter.kakao.exception.KakaoRoutingException;
import com.example.restplace.routing.domain.RoutedCandidateResult;
import com.example.restplace.routing.domain.RoutedPlaceCandidate;
import com.example.restplace.routing.service.CandidateRouteService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;

import java.time.Clock;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;

@Service
public class DrivingRecommendationService {

    private static final Logger LOGGER = LoggerFactory.getLogger(
            DrivingRecommendationService.class
    );
    private static final String KOREA_EXPRESSWAY = "KOREA_EXPRESSWAY";
    private static final Comparator<RoutedPlaceCandidate> FINAL_ORDER =
            Comparator.comparingLong(
                            (RoutedPlaceCandidate candidate) ->
                                    candidate.route().durationSeconds()
                    )
                    .thenComparingLong(
                            (RoutedPlaceCandidate candidate) ->
                                    candidate.route().roadDistanceMeters()
                    )
                    .thenComparing(
                            Comparator.comparingDouble(
                                            (RoutedPlaceCandidate candidate) ->
                                                    candidate.candidate()
                                                            .candidatePriorityScore()
                                    )
                                    .reversed()
                    )
                    .thenComparingDouble(
                            (RoutedPlaceCandidate candidate) ->
                                    candidate.candidate()
                                    .straightDistanceMeters()
                    )
                    .thenComparingLong(
                            (RoutedPlaceCandidate candidate) ->
                                    candidate.candidate().place().id()
                    );

    private final DrivingStateService drivingStateService;
    private final CandidateSelectionService candidateSelectionService;
    private final CandidateRouteService candidateRouteService;
    private final RecommendationProperties properties;
    private final Clock clock;

    public DrivingRecommendationService(
            DrivingStateService drivingStateService,
            CandidateSelectionService candidateSelectionService,
            CandidateRouteService candidateRouteService,
            RecommendationProperties properties,
            Clock clock
    ) {
        this.drivingStateService = drivingStateService;
        this.candidateSelectionService = candidateSelectionService;
        this.candidateRouteService = candidateRouteService;
        this.properties = properties;
        this.clock = clock;
    }

    public DrivingRecommendationResult recommend() {
        CurrentDrivingContext context = drivingStateService.currentContext();
        CandidateSelectionResult selection =
                candidateSelectionService.selectCandidates(context);
        if (selection.status() == CandidateSelectionStatus.NO_LOCATION) {
            return empty(RecommendationStatus.NO_LOCATION, selection, null);
        }
        if (selection.status() == CandidateSelectionStatus.NO_CANDIDATES) {
            return empty(RecommendationStatus.NO_CANDIDATES, selection, null);
        }

        RoutedCandidateResult routed;
        try {
            routed = candidateRouteService.routeCandidates(context, selection);
        } catch (KakaoRoutingException exception) {
            LOGGER.warn(
                    "Recommendation routing unavailable: errorType={}",
                    exception.errorType()
            );
            throw new RoutingUnavailableException(
                    failureType(exception.errorType())
            );
        }

        List<RoutedPlaceCandidate> successful = routed.candidates().stream()
                .filter(candidate -> candidate.route().successful())
                .sorted(FINAL_ORDER)
                .toList();
        if (successful.isEmpty()) {
            return empty(
                    RecommendationStatus.NO_ROUTABLE_CANDIDATES,
                    selection,
                    routed
            );
        }

        List<RecommendedPlace> recommendations = new ArrayList<>();
        for (int index = 0;
             index < Math.min(properties.maxResults(), successful.size());
             index++) {
            recommendations.add(toRecommendation(index + 1, successful.get(index)));
        }
        return result(
                RecommendationStatus.READY,
                selection,
                routed,
                recommendations
        );
    }

    /**
     * 카카오 오류를 Provider와 무관한 분류로 옮긴다.
     *
     * <p>사전 계산이 재시도 간격을 정하는 데만 쓰며 공개 응답은 세 값 모두 503이다.
     * 다중 Routing Provider를 도입하면 이 변환을 각 adapter로 내린다(ADR-017).
     */
    private RoutingFailureType failureType(KakaoRoutingErrorType errorType) {
        return switch (errorType) {
            case RATE_LIMITED -> RoutingFailureType.RATE_LIMITED;
            case MISSING_API_KEY, AUTHENTICATION_FAILED ->
                    RoutingFailureType.AUTHENTICATION_FAILED;
            case REMOTE_SERVER_ERROR, TIMEOUT, MALFORMED_RESPONSE,
                 INVALID_REQUEST -> RoutingFailureType.TEMPORARY;
        };
    }

    private RecommendedPlace toRecommendation(
            int rank,
            RoutedPlaceCandidate routedCandidate
    ) {
        var candidate = routedCandidate.candidate();
        var place = candidate.place();
        long etaSeconds = routedCandidate.route().durationSeconds();
        long etaMinutes = etaMinutes(etaSeconds);
        return new RecommendedPlace(
                rank,
                place.id(),
                place.name(),
                place.category(),
                place.source(),
                place.latitude(),
                place.longitude(),
                candidate.straightDistanceMeters(),
                routedCandidate.route().roadDistanceMeters(),
                etaSeconds,
                etaMinutes,
                candidate.directionBand(),
                reasons(routedCandidate, etaMinutes)
        );
    }

    private List<String> reasons(
            RoutedPlaceCandidate routedCandidate,
            long etaMinutes
    ) {
        List<String> reasons = new ArrayList<>();
        reasons.add("자동차로 약 " + etaMinutes + "분 거리");
        var candidate = routedCandidate.candidate();
        if (candidate.directionApplied()
                && candidate.directionBand() == DirectionBand.FORWARD) {
            reasons.add("현재 진행 방향과 가까움");
        }
        if (KOREA_EXPRESSWAY.equals(candidate.place().source())) {
            reasons.add("한국도로공사 공식 휴게소");
        }
        return List.copyOf(reasons);
    }

    private long etaMinutes(long etaSeconds) {
        return etaSeconds == 0L ? 0L : Math.floorDiv(etaSeconds - 1L, 60L) + 1L;
    }

    private DrivingRecommendationResult empty(
            RecommendationStatus status,
            CandidateSelectionResult selection,
            RoutedCandidateResult routed
    ) {
        return result(status, selection, routed, List.of());
    }

    private DrivingRecommendationResult result(
            RecommendationStatus status,
            CandidateSelectionResult selection,
            RoutedCandidateResult routed,
            List<RecommendedPlace> recommendations
    ) {
        return new DrivingRecommendationResult(
                status,
                clock.instant(),
                selection.directionContextAvailable(),
                selection.directionApplied(),
                selection.originalCandidateCount(),
                selection.selectedCandidateCount(),
                routed == null ? 0 : routed.requestedCandidateCount(),
                routed == null ? 0 : routed.successfulCandidateCount(),
                routed == null ? 0 : routed.failedCandidateCount(),
                recommendations
        );
    }
}
