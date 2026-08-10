package com.example.restplace.recommendation.config;

import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.annotation.EnableScheduling;

@Configuration
@EnableScheduling
@EnableConfigurationProperties({
        RecommendationProperties.class,
        RecommendationPrewarmProperties.class
})
public class RecommendationConfiguration {
}
