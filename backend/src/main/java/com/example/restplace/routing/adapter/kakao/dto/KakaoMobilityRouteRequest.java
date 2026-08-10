package com.example.restplace.routing.adapter.kakao.dto;

import java.util.List;

public record KakaoMobilityRouteRequest(
        Coordinate origin,
        List<Destination> destinations,
        int radius,
        String priority
) {

    public KakaoMobilityRouteRequest {
        destinations = List.copyOf(destinations);
    }

    public record Coordinate(double x, double y) {
    }

    public record Destination(double x, double y, String key) {
    }
}
