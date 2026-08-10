package com.example.restplace.recommendation.controller;

import com.example.restplace.recommendation.dto.DrivingRecommendationResponse;
import com.example.restplace.recommendation.service.DrivingRecommendationQueryService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/driving/recommendations")
public class DrivingRecommendationController {

    private final DrivingRecommendationQueryService service;

    public DrivingRecommendationController(
            DrivingRecommendationQueryService service
    ) {
        this.service = service;
    }

    @GetMapping
    public ResponseEntity<DrivingRecommendationResponse> recommendations() {
        return ResponseEntity.ok(
                DrivingRecommendationResponse.from(service.currentView())
        );
    }
}
