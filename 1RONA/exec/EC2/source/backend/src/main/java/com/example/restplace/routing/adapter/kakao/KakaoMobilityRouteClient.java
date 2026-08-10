package com.example.restplace.routing.adapter.kakao;

import com.example.restplace.routing.adapter.kakao.dto.KakaoMobilityRouteRequest;
import com.example.restplace.routing.adapter.kakao.dto.KakaoMobilityRouteResponse;
import com.example.restplace.routing.adapter.kakao.exception.KakaoRoutingErrorType;
import com.example.restplace.routing.adapter.kakao.exception.KakaoRoutingException;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.HttpStatusCode;
import org.springframework.stereotype.Component;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestClientResponseException;

import java.net.SocketTimeoutException;

@Component
public class KakaoMobilityRouteClient {

    static final String MULTI_DESTINATION_PATH =
            "/v1/destinations/directions";

    private final RestClient restClient;
    private final KakaoMobilityRoutingProperties properties;

    public KakaoMobilityRouteClient(
            @Qualifier("kakaoMobilityRestClient") RestClient restClient,
            KakaoMobilityRoutingProperties properties
    ) {
        this.restClient = restClient;
        this.properties = properties;
    }

    public KakaoMobilityRouteResponse calculateRoutes(
            KakaoMobilityRouteRequest request
    ) {
        if (!properties.hasApiKey()) {
            throw new KakaoRoutingException(
                    KakaoRoutingErrorType.MISSING_API_KEY
            );
        }

        try {
            KakaoMobilityRouteResponse response = restClient.post()
                    .uri(MULTI_DESTINATION_PATH)
                    .header(
                            HttpHeaders.AUTHORIZATION,
                            "KakaoAK " + properties.restApiKey()
                    )
                    .contentType(MediaType.APPLICATION_JSON)
                    .accept(MediaType.APPLICATION_JSON)
                    .body(request)
                    .retrieve()
                    .body(KakaoMobilityRouteResponse.class);
            if (response == null || response.routes() == null) {
                throw new KakaoRoutingException(
                        KakaoRoutingErrorType.MALFORMED_RESPONSE
                );
            }
            return response;
        } catch (RestClientResponseException exception) {
            throw new KakaoRoutingException(
                    mapHttpStatus(exception.getStatusCode())
            );
        } catch (ResourceAccessException exception) {
            throw new KakaoRoutingException(KakaoRoutingErrorType.TIMEOUT);
        } catch (KakaoRoutingException exception) {
            throw exception;
        } catch (RestClientException exception) {
            if (hasSocketTimeoutCause(exception)) {
                throw new KakaoRoutingException(
                        KakaoRoutingErrorType.TIMEOUT
                );
            }
            throw new KakaoRoutingException(
                    KakaoRoutingErrorType.MALFORMED_RESPONSE
            );
        }
    }

    private boolean hasSocketTimeoutCause(Throwable failure) {
        Throwable current = failure;
        while (current != null) {
            if (current instanceof SocketTimeoutException) {
                return true;
            }
            current = current.getCause();
        }
        return false;
    }

    private KakaoRoutingErrorType mapHttpStatus(HttpStatusCode status) {
        int value = status.value();
        if (value == 401 || value == 403) {
            return KakaoRoutingErrorType.AUTHENTICATION_FAILED;
        }
        if (value == 429) {
            return KakaoRoutingErrorType.RATE_LIMITED;
        }
        if (value >= 500) {
            return KakaoRoutingErrorType.REMOTE_SERVER_ERROR;
        }
        return KakaoRoutingErrorType.INVALID_REQUEST;
    }
}
