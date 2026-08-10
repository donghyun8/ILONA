package com.example.restplace.recommendation.candidate.support;

import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.recommendation.candidate.config.CandidateSelectionProperties;

import java.util.EnumMap;
import java.util.Map;

public final class CandidateSelectionPropertiesTestFixture {

    private CandidateSelectionPropertiesTestFixture() {
    }

    public static CandidateSelectionProperties defaultProperties() {
        return builder().build();
    }

    public static Builder builder() {
        return new Builder();
    }

    public static final class Builder {

        private double searchRadiusMeters = 20_000.0;
        private int searchLimit = 100;
        private int routingCandidateLimit = 15;
        private double distanceWeight = 30.0;
        private double directionWeight = 20.0;
        private double minBearingDistanceMeters = 1.0;
        private Map<PlaceCategory, Double> typeScores = new EnumMap<>(
                CandidateSelectionProperties.defaultTypeScores()
        );

        public Builder searchRadiusMeters(double value) {
            this.searchRadiusMeters = value;
            return this;
        }

        public Builder searchLimit(int value) {
            this.searchLimit = value;
            return this;
        }

        public Builder routingCandidateLimit(int value) {
            this.routingCandidateLimit = value;
            return this;
        }

        public Builder distanceWeight(double value) {
            this.distanceWeight = value;
            return this;
        }

        public Builder directionWeight(double value) {
            this.directionWeight = value;
            return this;
        }

        public Builder minBearingDistanceMeters(double value) {
            this.minBearingDistanceMeters = value;
            return this;
        }

        public Builder typeScore(PlaceCategory category, double value) {
            this.typeScores.put(category, value);
            return this;
        }

        public Builder typeScores(Map<PlaceCategory, Double> value) {
            this.typeScores = value;
            return this;
        }

        public CandidateSelectionProperties build() {
            return new CandidateSelectionProperties(
                    searchRadiusMeters,
                    searchLimit,
                    routingCandidateLimit,
                    distanceWeight,
                    directionWeight,
                    minBearingDistanceMeters,
                    typeScores
            );
        }
    }
}
