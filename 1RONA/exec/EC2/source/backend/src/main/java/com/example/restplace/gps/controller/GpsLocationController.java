package com.example.restplace.gps.controller;

import com.example.restplace.gps.dto.request.GpsLocationRequest;
import com.example.restplace.gps.dto.response.GpsLocationResponse;
import com.example.restplace.gps.service.GpsLocationService;
import jakarta.validation.Valid;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1/driving")
public class GpsLocationController {

    private final GpsLocationService service;

    public GpsLocationController(GpsLocationService service) {
        this.service = service;
    }

    @PostMapping("/location")
    public ResponseEntity<GpsLocationResponse> receive(
            @Valid @RequestBody GpsLocationRequest request
    ) {
        return ResponseEntity.ok(
                GpsLocationResponse.accepted(service.receive(request))
        );
    }
}
