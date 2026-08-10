package com.example.restplace.routing.adapter.kakao.dto;

import com.fasterxml.jackson.annotation.JsonProperty;

import java.util.List;

public record KakaoMobilityRouteResponse(
        @JsonProperty("trans_id")
        String transactionId,
        List<Route> routes
) {

    public record Route(
            @JsonProperty("result_code")
            Integer resultCode,
            @JsonProperty("result_msg")
            String resultMessage,
            String key,
            Summary summary
    ) {
    }

    public record Summary(
            Long distance,
            Long duration
    ) {
    }
}
