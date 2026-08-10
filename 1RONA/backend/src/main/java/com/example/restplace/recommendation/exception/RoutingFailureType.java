package com.example.restplace.recommendation.exception;

/**
 * Routing Provider 실패를 Provider와 무관하게 분류한 값.
 *
 * <p>사전 계산이 재시도 간격을 정할 때 쓴다. 공개 API 응답은 세 값 모두 동일하게
 * 503 {@code ROUTING_UNAVAILABLE}로 처리하며 Provider 상세 오류는 노출하지 않는다.
 */
public enum RoutingFailureType {

    /** 호출량 제한. 같은 주기로 재시도하면 제한이 길어질 수 있어 억제가 필요하다. */
    RATE_LIMITED,

    /** 키 누락이나 인증 실패. 설정을 고치기 전까지 재시도가 무의미하다. */
    AUTHENTICATION_FAILED,

    /** timeout, 원격 서버 오류, 응답 형식 오류처럼 다음 주기에 회복될 수 있는 실패. */
    TEMPORARY
}
