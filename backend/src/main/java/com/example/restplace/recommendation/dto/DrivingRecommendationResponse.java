package com.example.restplace.recommendation.dto;

import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.recommendation.candidate.domain.DirectionBand;
import com.example.restplace.recommendation.domain.DrivingRecommendationResult;
import com.example.restplace.recommendation.domain.RecommendationStatus;
import com.example.restplace.recommendation.domain.RecommendationView;
import com.example.restplace.recommendation.domain.RecommendedPlace;

import java.time.Instant;
import java.util.List;

public record DrivingRecommendationResponse(
        RecommendationStatus status,
        Instant generatedAt,
        boolean cached,
        long snapshotAgeMillis,
        boolean stale,
        boolean directionContextAvailable,
        boolean directionApplied,
        int searchedCandidateCount,
        int preRoutingCandidateCount,
        int routingRequestedCount,
        int routingSuccessCount,
        int routingFailureCount,
        List<Item> recommendations
) {

    public static DrivingRecommendationResponse from(RecommendationView view) {
        DrivingRecommendationResult result = view.result();
        return new DrivingRecommendationResponse(
                result.status(),
                result.generatedAt(),
                view.cached(),
                view.snapshotAgeMillis(),
                view.stale(),
                result.directionContextAvailable(),
                result.directionApplied(),
                result.searchedCandidateCount(),
                result.preRoutingCandidateCount(),
                result.routingRequestedCount(),
                result.routingSuccessCount(),
                result.routingFailureCount(),
                result.recommendations().stream().map(Item::from).toList()
        );
    }

    public record Item(
            int rank,
            long placeId,
            String name,
            PlaceCategory category,
            String source,
            double latitude,
            double longitude,
            double straightDistanceMeters,
            long roadDistanceMeters,
            long etaSeconds,
            long etaMinutes,
            DirectionBand directionBand,
            List<String> reasons
    ) {

        private static Item from(RecommendedPlace place) {
            return new Item(
                    place.rank(),
                    place.placeId(),
                    place.name(),
                    place.category(),
                    place.source(),
                    place.latitude(),
                    place.longitude(),
                    place.straightDistanceMeters(),
                    place.roadDistanceMeters(),
                    place.etaSeconds(),
                    place.etaMinutes(),
                    place.directionBand(),
                    place.reasons()
            );
        }
    }
}
