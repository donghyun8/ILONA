package com.example.restplace.routing.domain;

import com.example.restplace.recommendation.candidate.domain.CandidateSelectionStatus;

import java.util.List;
import java.util.Objects;

public record RoutedCandidateResult(
        CandidateSelectionStatus candidateSelectionStatus,
        int requestedCandidateCount,
        int successfulCandidateCount,
        int failedCandidateCount,
        List<RoutedPlaceCandidate> candidates
) {

    public RoutedCandidateResult {
        Objects.requireNonNull(
                candidateSelectionStatus,
                "candidateSelectionStatus must not be null."
        );
        candidates = List.copyOf(
                Objects.requireNonNull(candidates, "candidates must not be null.")
        );
        if (requestedCandidateCount < 0
                || successfulCandidateCount < 0
                || failedCandidateCount < 0) {
            throw new IllegalArgumentException(
                    "candidate counts must be non-negative."
            );
        }
        if (requestedCandidateCount != candidates.size()
                || successfulCandidateCount + failedCandidateCount
                != requestedCandidateCount) {
            throw new IllegalArgumentException(
                    "candidate counts must match routed candidates."
            );
        }
        long actualSuccessCount = candidates.stream()
                .filter(candidate -> candidate.route().successful())
                .count();
        if (successfulCandidateCount != actualSuccessCount) {
            throw new IllegalArgumentException(
                    "successfulCandidateCount must match candidates."
            );
        }
    }

    public static RoutedCandidateResult empty(
            CandidateSelectionStatus status
    ) {
        return new RoutedCandidateResult(status, 0, 0, 0, List.of());
    }
}
