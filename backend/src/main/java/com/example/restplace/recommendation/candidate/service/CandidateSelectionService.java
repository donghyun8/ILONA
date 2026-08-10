package com.example.restplace.recommendation.candidate.service;

import com.example.restplace.gps.domain.CurrentDrivingContext;
import com.example.restplace.gps.service.DrivingStateService;
import com.example.restplace.place.query.NearbyPlaceSearchCondition;
import com.example.restplace.place.service.NearbyPlaceSearchService;
import com.example.restplace.recommendation.candidate.config.CandidateSelectionProperties;
import com.example.restplace.recommendation.candidate.domain.CandidateSelectionResult;
import com.example.restplace.recommendation.candidate.domain.CandidateSelectionStatus;
import com.example.restplace.recommendation.candidate.domain.PreRoutingPlaceCandidate;
import com.example.restplace.recommendation.candidate.policy.CandidateRankingPolicy;
import com.example.restplace.recommendation.candidate.policy.DirectionPolicy;
import org.springframework.stereotype.Service;

import java.util.Comparator;
import java.util.List;
import java.util.Objects;

@Service
public class CandidateSelectionService {

    private static final Comparator<PreRoutingPlaceCandidate> CANDIDATE_ORDER =
            Comparator.comparingDouble(
                            PreRoutingPlaceCandidate::candidatePriorityScore
                    )
                    .reversed()
                    .thenComparingDouble(
                            PreRoutingPlaceCandidate::straightDistanceMeters
                    )
                    .thenComparing(
                            Comparator.comparingDouble(
                                            PreRoutingPlaceCandidate::
                                                    typePriorityScore
                                    )
                                    .reversed()
                    )
                    .thenComparingLong(candidate -> candidate.place().id());

    private final DrivingStateService drivingStateService;
    private final NearbyPlaceSearchService nearbyPlaceSearchService;
    private final CandidateRankingPolicy rankingPolicy;
    private final DirectionPolicy directionPolicy;
    private final CandidateSelectionProperties properties;

    public CandidateSelectionService(
            DrivingStateService drivingStateService,
            NearbyPlaceSearchService nearbyPlaceSearchService,
            CandidateRankingPolicy rankingPolicy,
            DirectionPolicy directionPolicy,
            CandidateSelectionProperties properties
    ) {
        this.drivingStateService = drivingStateService;
        this.nearbyPlaceSearchService = nearbyPlaceSearchService;
        this.rankingPolicy = rankingPolicy;
        this.directionPolicy = directionPolicy;
        this.properties = properties;
    }

    public CandidateSelectionResult selectCandidates() {
        return selectCandidates(drivingStateService.currentContext());
    }

    public CandidateSelectionResult selectCandidates(
            CurrentDrivingContext context
    ) {
        Objects.requireNonNull(context, "context must not be null.");
        if (!context.hasLocation()) {
            return empty(CandidateSelectionStatus.NO_LOCATION, false);
        }
        boolean directionContextAvailable =
                directionPolicy.isDirectionApplicable(context);

        var condition = new NearbyPlaceSearchCondition(
                context.latitude().doubleValue(),
                context.longitude().doubleValue(),
                properties.searchRadiusMeters(),
                properties.searchLimit(),
                List.of()
        );
        var nearbyPlaces = nearbyPlaceSearchService.findNearby(condition);
        if (nearbyPlaces.isEmpty()) {
            return empty(
                    CandidateSelectionStatus.NO_CANDIDATES,
                    directionContextAvailable
            );
        }

        List<PreRoutingPlaceCandidate> selected = nearbyPlaces.stream()
                .map(place -> rankingPolicy.rank(context, place))
                .sorted(CANDIDATE_ORDER)
                .limit(properties.routingCandidateLimit())
                .toList();
        int directionAppliedCandidateCount = Math.toIntExact(
                selected.stream()
                        .filter(PreRoutingPlaceCandidate::directionApplied)
                        .count()
        );

        return new CandidateSelectionResult(
                CandidateSelectionStatus.SELECTED,
                directionContextAvailable,
                directionAppliedCandidateCount > 0,
                directionAppliedCandidateCount,
                properties.searchRadiusMeters(),
                properties.searchLimit(),
                properties.routingCandidateLimit(),
                nearbyPlaces.size(),
                selected.size(),
                selected
        );
    }

    private CandidateSelectionResult empty(
            CandidateSelectionStatus status,
            boolean directionContextAvailable
    ) {
        return CandidateSelectionResult.empty(
                status,
                directionContextAvailable,
                properties.searchRadiusMeters(),
                properties.searchLimit(),
                properties.routingCandidateLimit()
        );
    }
}
