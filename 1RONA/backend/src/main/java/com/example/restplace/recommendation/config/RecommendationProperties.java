package com.example.restplace.recommendation.config;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;
import org.springframework.validation.annotation.Validated;

@Validated
@ConfigurationProperties(prefix = "app.recommendation")
public record RecommendationProperties(
        @Min(value = 1, message = "추천 결과 상한은 1 이상이어야 합니다.")
        @Max(value = 3, message = "추천 결과 상한은 3 이하여야 합니다.")
        @DefaultValue(DEFAULT_MAX_RESULTS)
        int maxResults
) {

    public static final String DEFAULT_MAX_RESULTS = "3";
}
