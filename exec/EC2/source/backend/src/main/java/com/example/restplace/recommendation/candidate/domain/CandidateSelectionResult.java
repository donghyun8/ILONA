package com.example.restplace.recommendation.candidate.domain;

import java.util.List;
import java.util.Objects;

public record CandidateSelectionResult(
        CandidateSelectionStatus status,
        boolean directionContextAvailable,
        boolean directionApplied,
        int directionAppliedCandidateCount,
        double searchRadiusMeters,
        int searchLimit,
        int routingCandidateLimit,
        int originalCandidateCount,
        int selectedCandidateCount,
        List<PreRoutingPlaceCandidate> candidates
) {

    public CandidateSelectionResult {
        Objects.requireNonNull(status, "status must not be null.");
        candidates = List.copyOf(
                Objects.requireNonNull(candidates, "candidates must not be null.")
        );
        if (originalCandidateCount < 0
                || selectedCandidateCount < 0
                || directionAppliedCandidateCount < 0) {
            throw new IllegalArgumentException(
                    "candidate counts must be non-negative."
            );
        }
        if (selectedCandidateCount != candidates.size()) {
            throw new IllegalArgumentException(
                    "selectedCandidateCount must match candidates size."
            );
        }
        if (selectedCandidateCount > originalCandidateCount) {
            throw new IllegalArgumentException(
                    "selected count must not exceed original count."
            );
        }
        long actualDirectionAppliedCount = candidates.stream()
                .filter(PreRoutingPlaceCandidate::directionApplied)
                .count();
        if (directionAppliedCandidateCount != actualDirectionAppliedCount) {
            throw new IllegalArgumentException(
                    "directionAppliedCandidateCount must match candidates."
            );
        }
        if (directionApplied != (directionAppliedCandidateCount > 0)) {
            throw new IllegalArgumentException(
                    "directionApplied must match applied candidate count."
            );
        }
        if (!directionContextAvailable && directionApplied) {
            throw new IllegalArgumentException(
                    "direction requires an available direction context."
            );
        }
    }

    public static CandidateSelectionResult empty(
            CandidateSelectionStatus status,
            boolean directionContextAvailable,
            double searchRadiusMeters,
            int searchLimit,
            int routingCandidateLimit
    ) {
        return new CandidateSelectionResult(
                status,
                directionContextAvailable,
                false,
                0,
                searchRadiusMeters,
                searchLimit,
                routingCandidateLimit,
                0,
                0,
                List.of()
        );
    }
}
