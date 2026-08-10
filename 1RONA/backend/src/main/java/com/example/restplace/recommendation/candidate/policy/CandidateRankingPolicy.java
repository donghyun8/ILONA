package com.example.restplace.recommendation.candidate.policy;

import com.example.restplace.gps.domain.CurrentDrivingContext;
import com.example.restplace.place.query.NearbyPlace;
import com.example.restplace.recommendation.candidate.config.CandidateSelectionProperties;
import com.example.restplace.recommendation.candidate.domain.PreRoutingPlaceCandidate;
import org.springframework.stereotype.Component;

import java.util.Objects;

@Component
public class CandidateRankingPolicy {

    private final CandidateSelectionProperties properties;
    private final PlaceTypePriorityPolicy typePriorityPolicy;
    private final DirectionPolicy directionPolicy;

    public CandidateRankingPolicy(
            CandidateSelectionProperties properties,
            PlaceTypePriorityPolicy typePriorityPolicy,
            DirectionPolicy directionPolicy
    ) {
        this.properties = properties;
        this.typePriorityPolicy = typePriorityPolicy;
        this.directionPolicy = directionPolicy;
    }

    public PreRoutingPlaceCandidate rank(
            CurrentDrivingContext context,
            NearbyPlace place
    ) {
        Objects.requireNonNull(context, "context must not be null.");
        Objects.requireNonNull(place, "place must not be null.");
        validateDistance(place.distanceMeters());

        double typePriorityScore = typePriorityPolicy.score(place.category());
        double distanceContribution = distanceContribution(
                place.distanceMeters()
        );
        var direction = directionPolicy.assess(context, place);
        double candidatePriorityScore = typePriorityScore
                + distanceContribution
                + direction.directionContribution();

        return new PreRoutingPlaceCandidate(
                place,
                direction.bearingToPlaceDegrees(),
                direction.angleDifferenceDegrees(),
                direction.directionBand(),
                direction.gpsConfidence(),
                direction.directionApplied(),
                typePriorityScore,
                distanceContribution,
                direction.directionContribution(),
                candidatePriorityScore
        );
    }

    public double distanceContribution(double distanceMeters) {
        validateDistance(distanceMeters);
        double closeness = 1.0 - Math.min(
                distanceMeters / properties.searchRadiusMeters(),
                1.0
        );
        return properties.distanceWeight() * closeness;
    }

    private void validateDistance(double distanceMeters) {
        if (!Double.isFinite(distanceMeters) || distanceMeters < 0.0) {
            throw new IllegalArgumentException(
                    "distanceMeters must be finite and non-negative."
            );
        }
    }
}
