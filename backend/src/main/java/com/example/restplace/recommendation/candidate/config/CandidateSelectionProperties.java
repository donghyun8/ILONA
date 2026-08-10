package com.example.restplace.recommendation.candidate.config;

import com.example.restplace.place.domain.PlaceCategory;
import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.Min;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.ConstructorBinding;
import org.springframework.boot.context.properties.bind.DefaultValue;
import org.springframework.validation.annotation.Validated;

import java.util.EnumMap;
import java.util.Map;

@Validated
@ConfigurationProperties(prefix = "app.candidate-selection")
public record CandidateSelectionProperties(
        @DecimalMax(
                value = DEFAULT_MAX_SEARCH_RADIUS_METERS,
                message = "후보 검색 반경은 100000m 이하여야 합니다."
        )
        @DefaultValue(DEFAULT_SEARCH_RADIUS_METERS)
        double searchRadiusMeters,

        @Min(value = 1, message = "검색 후보 상한은 1 이상이어야 합니다.")
        @DefaultValue(DEFAULT_SEARCH_LIMIT)
        int searchLimit,

        @Min(value = 1, message = "Routing 후보 상한은 1 이상이어야 합니다.")
        @DefaultValue(DEFAULT_ROUTING_CANDIDATE_LIMIT)
        int routingCandidateLimit,

        @DefaultValue(DEFAULT_DISTANCE_WEIGHT)
        double distanceWeight,

        @DefaultValue(DEFAULT_DIRECTION_WEIGHT)
        double directionWeight,

        @DefaultValue(DEFAULT_MIN_BEARING_DISTANCE_METERS)
        double minBearingDistanceMeters,

        @DefaultValue
        Map<PlaceCategory, Double> typeScores
) {

    public static final String DEFAULT_SEARCH_RADIUS_METERS = "20000.0";
    public static final String DEFAULT_MAX_SEARCH_RADIUS_METERS = "100000.0";
    public static final String DEFAULT_SEARCH_LIMIT = "100";
    public static final String DEFAULT_ROUTING_CANDIDATE_LIMIT = "15";
    public static final String DEFAULT_DISTANCE_WEIGHT = "30.0";
    public static final String DEFAULT_DIRECTION_WEIGHT = "20.0";
    public static final String DEFAULT_MIN_BEARING_DISTANCE_METERS = "1.0";
    public static final int MAX_SEARCH_LIMIT = 100;
    public static final int MAX_ROUTING_CANDIDATE_LIMIT = 20;

    private static final Map<PlaceCategory, Double> DEFAULT_TYPE_SCORES =
            Map.of(
                    PlaceCategory.DROWSINESS_SHELTER, 50.0,
                    PlaceCategory.REST_AREA, 45.0,
                    PlaceCategory.PARKING, 30.0,
                    PlaceCategory.CAFE, 15.0,
                    PlaceCategory.CONVENIENCE_STORE, 10.0
            );

    @ConstructorBinding
    public CandidateSelectionProperties {
        EnumMap<PlaceCategory, Double> mergedScores =
                new EnumMap<>(DEFAULT_TYPE_SCORES);
        if (typeScores != null) {
            mergedScores.putAll(typeScores);
        }
        typeScores = Map.copyOf(mergedScores);
    }

    public double typeScore(PlaceCategory category) {
        Double score = typeScores.get(category);
        if (score == null) {
            throw new IllegalStateException(
                    "후보 유형 점수가 없습니다: " + category
            );
        }
        return score;
    }

    @AssertTrue(message = "후보 검색 반경은 유한한 양수여야 합니다.")
    public boolean isSearchRadiusValid() {
        return Double.isFinite(searchRadiusMeters) && searchRadiusMeters > 0.0;
    }

    @AssertTrue(message = "검색 후보 상한은 100 이하여야 합니다.")
    public boolean isSearchLimitValid() {
        return searchLimit <= MAX_SEARCH_LIMIT;
    }

    @AssertTrue(
            message = "Routing 후보 상한은 검색 후보 상한 이하이며 20 이하여야 합니다."
    )
    public boolean isRoutingCandidateLimitValid() {
        return routingCandidateLimit <= searchLimit
                && routingCandidateLimit <= MAX_ROUTING_CANDIDATE_LIMIT;
    }

    @AssertTrue(message = "후보 가중치는 유한한 0 이상 값이어야 합니다.")
    public boolean isWeightsValid() {
        return isFiniteNonNegative(distanceWeight)
                && isFiniteNonNegative(directionWeight);
    }

    @AssertTrue(message = "bearing 최소 거리는 유한한 0 이상 값이어야 합니다.")
    public boolean isMinBearingDistanceValid() {
        return isFiniteNonNegative(minBearingDistanceMeters);
    }

    @AssertTrue(
            message = "장소 유형 점수는 유한한 0 이상 값이어야 합니다."
    )
    public boolean isTypeScoresValid() {
        return typeScores.values().stream()
                .allMatch(CandidateSelectionProperties::isFiniteNonNegative);
    }

    public static Map<PlaceCategory, Double> defaultTypeScores() {
        return DEFAULT_TYPE_SCORES;
    }

    private static boolean isFiniteNonNegative(double value) {
        return Double.isFinite(value) && value >= 0.0;
    }
}
