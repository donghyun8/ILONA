package com.example.restplace.recommendation.candidate.domain;

import com.example.restplace.place.query.NearbyPlace;

import java.util.Objects;

public record PreRoutingPlaceCandidate(
        NearbyPlace place,
        Double bearingToPlaceDegrees,
        Double angleDifferenceDegrees,
        DirectionBand directionBand,
        Double gpsConfidence,
        boolean directionApplied,
        double typePriorityScore,
        double distanceContribution,
        double directionContribution,
        double candidatePriorityScore
) {

    public PreRoutingPlaceCandidate {
        Objects.requireNonNull(place, "place must not be null.");
        Objects.requireNonNull(
                directionBand,
                "directionBand must not be null."
        );
        requireFinite(typePriorityScore, "typePriorityScore");
        requireFinite(distanceContribution, "distanceContribution");
        requireFinite(directionContribution, "directionContribution");
        requireFinite(candidatePriorityScore, "candidatePriorityScore");
        if (bearingToPlaceDegrees != null) {
            requireFinite(bearingToPlaceDegrees, "bearingToPlaceDegrees");
        }
        if (angleDifferenceDegrees != null) {
            requireFinite(angleDifferenceDegrees, "angleDifferenceDegrees");
        }
        if (gpsConfidence != null) {
            requireFinite(gpsConfidence, "gpsConfidence");
        }
    }

    public double straightDistanceMeters() {
        return place.distanceMeters();
    }

    private static void requireFinite(double value, String fieldName) {
        if (!Double.isFinite(value)) {
            throw new IllegalArgumentException(fieldName + " must be finite.");
        }
    }
}
