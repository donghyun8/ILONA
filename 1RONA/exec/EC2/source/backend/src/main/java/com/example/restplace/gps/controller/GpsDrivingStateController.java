package com.example.restplace.gps.controller;

import com.example.restplace.gps.dto.response.GpsDrivingStateResponse;
import com.example.restplace.gps.service.DrivingStateService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/driving")
public class GpsDrivingStateController {

    private final DrivingStateService service;

    public GpsDrivingStateController(DrivingStateService service) {
        this.service = service;
    }

    @GetMapping("/state")
    public ResponseEntity<GpsDrivingStateResponse> currentState() {
        return ResponseEntity.ok(GpsDrivingStateResponse.from(service.currentState()));
    }
}
