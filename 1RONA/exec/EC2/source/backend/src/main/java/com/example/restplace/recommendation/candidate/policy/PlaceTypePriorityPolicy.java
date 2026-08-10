package com.example.restplace.recommendation.candidate.policy;

import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.recommendation.candidate.config.CandidateSelectionProperties;
import org.springframework.stereotype.Component;

import java.util.Objects;

@Component
public class PlaceTypePriorityPolicy {

    private final CandidateSelectionProperties properties;

    public PlaceTypePriorityPolicy(CandidateSelectionProperties properties) {
        this.properties = properties;
    }

    public double score(PlaceCategory category) {
        return properties.typeScore(
                Objects.requireNonNull(category, "category must not be null.")
        );
    }
}
