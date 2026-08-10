package com.example.restplace.recommendation.candidate.config;

import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Configuration;

@Configuration
@EnableConfigurationProperties(CandidateSelectionProperties.class)
public class CandidateSelectionConfiguration {
}
