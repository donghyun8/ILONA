package com.example.restplace.routing.adapter.kakao.exception;

import java.util.Objects;

public class KakaoRoutingException extends RuntimeException {

    private final KakaoRoutingErrorType errorType;

    public KakaoRoutingException(KakaoRoutingErrorType errorType) {
        super("Kakao routing request failed: " + errorType);
        this.errorType = Objects.requireNonNull(
                errorType,
                "errorType must not be null."
        );
    }

    public KakaoRoutingErrorType errorType() {
        return errorType;
    }
}
