package com.example.restplace.place.external.koreaexpressway;

import com.example.restplace.place.external.koreaexpressway.dto.KoreaExpresswayRestAreaResponse;
import com.example.restplace.place.external.koreaexpressway.exception.KoreaExpresswayApiException;
import com.example.restplace.place.external.koreaexpressway.exception.KoreaExpresswayErrorType;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatusCode;
import org.springframework.stereotype.Component;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestClientResponseException;

import java.time.Duration;
import java.time.ZonedDateTime;
import java.time.format.DateTimeFormatter;

@Component
public class KoreaExpresswayApiClient {

    static final String REST_AREA_PATH =
            "/openapi/locationinfo/locationinfoRest";
    private static final Duration MAX_RETRY_DELAY = Duration.ofSeconds(30);

    private final RestClient restClient;
    private final KoreaExpresswayProperties properties;
    private final Sleeper sleeper;

    @Autowired
    public KoreaExpresswayApiClient(
            @Qualifier("koreaExpresswayRestClient") RestClient restClient,
            KoreaExpresswayProperties properties
    ) {
        this(restClient, properties, Thread::sleep);
    }

    KoreaExpresswayApiClient(
            RestClient restClient,
            KoreaExpresswayProperties properties,
            Sleeper sleeper
    ) {
        this.restClient = restClient;
        this.properties = properties;
        this.sleeper = sleeper;
    }

    public KoreaExpresswayRestAreaResponse fetchPage(
            int pageNumber,
            int pageSize
    ) {
        if (!properties.hasApiKey()) {
            throw new KoreaExpresswayApiException(
                    KoreaExpresswayErrorType.AUTHENTICATION_FAILED,
                    pageNumber
            );
        }
        if (pageNumber < 1 || pageSize < 1) {
            throw new IllegalArgumentException(
                    "pageNumber and pageSize must be positive."
            );
        }

        KoreaExpresswayApiException lastFailure = null;
        Duration retryAfter = null;
        for (int attempt = 0; attempt <= properties.maxRetries(); attempt++) {
            try {
                KoreaExpresswayRestAreaResponse response = restClient.get()
                        .uri(uriBuilder -> uriBuilder
                                .path(REST_AREA_PATH)
                                .queryParam("key", properties.apiKey())
                                .queryParam("type", "json")
                                .queryParam("pageNo", pageNumber)
                                .queryParam("numOfRows", pageSize)
                                .build())
                        .retrieve()
                        .body(KoreaExpresswayRestAreaResponse.class);

                return validateResponse(response, pageNumber);
            } catch (RestClientResponseException exception) {
                KoreaExpresswayErrorType errorType = mapHttpStatus(
                        exception.getStatusCode()
                );
                lastFailure = new KoreaExpresswayApiException(
                        errorType,
                        pageNumber
                );
                retryAfter = retryAfter(exception.getResponseHeaders());
                if (!isRetryable(errorType)
                        || attempt == properties.maxRetries()) {
                    throw lastFailure;
                }
            } catch (ResourceAccessException exception) {
                lastFailure = new KoreaExpresswayApiException(
                        KoreaExpresswayErrorType.REMOTE_SERVER_ERROR,
                        pageNumber
                );
                retryAfter = null;
                if (attempt == properties.maxRetries()) {
                    throw lastFailure;
                }
            } catch (RestClientException exception) {
                throw new KoreaExpresswayApiException(
                        KoreaExpresswayErrorType.MALFORMED_RESPONSE,
                        pageNumber
                );
            }

            sleepBeforeRetry(attempt, retryAfter, pageNumber);
        }

        throw lastFailure == null
                ? new KoreaExpresswayApiException(
                        KoreaExpresswayErrorType.REMOTE_SERVER_ERROR,
                        pageNumber
                )
                : lastFailure;
    }

    private KoreaExpresswayRestAreaResponse validateResponse(
            KoreaExpresswayRestAreaResponse response,
            int pageNumber
    ) {
        if (response == null) {
            throw new KoreaExpresswayApiException(
                    KoreaExpresswayErrorType.EMPTY_RESPONSE,
                    pageNumber
            );
        }
        if (response.code() == null) {
            throw new KoreaExpresswayApiException(
                    KoreaExpresswayErrorType.MALFORMED_RESPONSE,
                    pageNumber
            );
        }
        if (!"SUCCESS".equalsIgnoreCase(response.code().trim())) {
            throw new KoreaExpresswayApiException(
                    mapApiError(response.code(), response.message()),
                    pageNumber
            );
        }
        if (response.count() == null || response.count() < 0) {
            throw new KoreaExpresswayApiException(
                    KoreaExpresswayErrorType.MALFORMED_RESPONSE,
                    pageNumber
            );
        }
        return response;
    }

    private KoreaExpresswayErrorType mapHttpStatus(HttpStatusCode status) {
        int value = status.value();
        if (value == 401 || value == 403) {
            return KoreaExpresswayErrorType.AUTHENTICATION_FAILED;
        }
        if (value == 429) {
            return KoreaExpresswayErrorType.RATE_LIMITED;
        }
        if (value >= 400 && value < 500) {
            return KoreaExpresswayErrorType.INVALID_REQUEST;
        }
        return KoreaExpresswayErrorType.REMOTE_SERVER_ERROR;
    }

    private KoreaExpresswayErrorType mapApiError(
            String code,
            String message
    ) {
        String combined = (code + " " + (message == null ? "" : message))
                .toUpperCase();
        if (combined.contains("AUTH") || combined.contains("인증")) {
            return KoreaExpresswayErrorType.AUTHENTICATION_FAILED;
        }
        if (combined.contains("LIMIT") || combined.contains("제한")) {
            return KoreaExpresswayErrorType.RATE_LIMITED;
        }
        return KoreaExpresswayErrorType.INVALID_REQUEST;
    }

    private boolean isRetryable(KoreaExpresswayErrorType errorType) {
        return errorType == KoreaExpresswayErrorType.RATE_LIMITED
                || errorType == KoreaExpresswayErrorType.REMOTE_SERVER_ERROR;
    }

    private void sleepBeforeRetry(
            int attempt,
            Duration retryAfter,
            int pageNumber
    ) {
        Duration exponential = properties.retryBackoff()
                .multipliedBy(1L << attempt);
        Duration delay = retryAfter == null ? exponential : retryAfter;
        if (delay.compareTo(MAX_RETRY_DELAY) > 0) {
            delay = MAX_RETRY_DELAY;
        }
        try {
            sleeper.sleep(delay);
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            throw new KoreaExpresswayApiException(
                    KoreaExpresswayErrorType.REMOTE_SERVER_ERROR,
                    pageNumber
            );
        }
    }

    private Duration retryAfter(HttpHeaders headers) {
        if (headers == null) {
            return null;
        }
        String value = headers.getFirst(HttpHeaders.RETRY_AFTER);
        if (value == null || value.isBlank()) {
            return null;
        }
        try {
            long seconds = Long.parseLong(value.trim());
            return Duration.ofSeconds(Math.max(seconds, 0));
        } catch (NumberFormatException ignored) {
            try {
                Duration duration = Duration.between(
                        ZonedDateTime.now(),
                        ZonedDateTime.parse(
                                value,
                                DateTimeFormatter.RFC_1123_DATE_TIME
                        )
                );
                return duration.isNegative() ? Duration.ZERO : duration;
            } catch (RuntimeException invalidDate) {
                return null;
            }
        }
    }

    @FunctionalInterface
    interface Sleeper {

        void sleep(Duration duration) throws InterruptedException;
    }
}
