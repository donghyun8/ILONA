package com.example.restplace.place.external.koreaexpressway;

import com.example.restplace.place.external.koreaexpressway.exception.KoreaExpresswayApiException;
import com.example.restplace.place.external.koreaexpressway.exception.KoreaExpresswayErrorType;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClient;

import java.net.URI;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.client.ExpectedCount.times;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.method;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.queryParam;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withServerError;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withStatus;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;
import static org.springframework.http.HttpMethod.GET;

class KoreaExpresswayApiClientTest {

    @Test
    void requestsOfficialPaginationFieldsAndParsesResponse() {
        var fixture = fixture(0);
        fixture.server().expect(requestTo(
                        "https://mock.ex/openapi/locationinfo/locationinfoRest"
                                + "?key=test-key&type=json&pageNo=2"
                                + "&numOfRows=3"
                ))
                .andExpect(method(GET))
                .andExpect(queryParam("key", "test-key"))
                .andExpect(queryParam("type", "json"))
                .andExpect(queryParam("pageNo", "2"))
                .andExpect(queryParam("numOfRows", "3"))
                .andRespond(withSuccess(
                        successJson(2, 3),
                        MediaType.APPLICATION_JSON
                ));

        var response = fixture.client().fetchPage(2, 3);

        assertThat(response.code()).isEqualTo("SUCCESS");
        assertThat(response.count()).isEqualTo(3);
        assertThat(response.pageNo()).isEqualTo(2);
        assertThat(response.list()).hasSize(1);
        assertThat(response.list().getFirst().serviceAreaCode())
                .isEqualTo("A00001");
        fixture.server().verify();
    }

    @Test
    void rejectsApiLevelAuthenticationFailureWithoutRetry() {
        var fixture = fixture(2);
        fixture.server().expect(requestTo(org.hamcrest.Matchers.anything()))
                .andRespond(withSuccess(
                        """
                        {
                          "count": 0,
                          "list": [],
                          "message": "인증키가 유효하지 않습니다.",
                          "code": "ERROR"
                        }
                        """,
                        MediaType.APPLICATION_JSON
                ));

        assertThatThrownBy(() -> fixture.client().fetchPage(1, 10))
                .isInstanceOfSatisfying(
                        KoreaExpresswayApiException.class,
                        exception -> assertThat(exception.errorType())
                                .isEqualTo(
                                        KoreaExpresswayErrorType
                                                .AUTHENTICATION_FAILED
                                )
                )
                .hasMessageNotContaining("test-key");
        assertThat(fixture.retryDelays()).isEmpty();
        fixture.server().verify();
    }

    @Test
    void retriesServerErrorsWithBoundedExponentialBackoff() {
        var fixture = fixture(2);
        fixture.server().expect(
                        times(2),
                        requestTo(org.hamcrest.Matchers.anything())
                )
                .andRespond(withServerError());
        fixture.server().expect(requestTo(org.hamcrest.Matchers.anything()))
                .andRespond(withSuccess(
                        successJson(1, 10),
                        MediaType.APPLICATION_JSON
                ));

        assertThat(fixture.client().fetchPage(1, 10).code())
                .isEqualTo("SUCCESS");
        assertThat(fixture.retryDelays()).containsExactly(
                Duration.ofMillis(10),
                Duration.ofMillis(20)
        );
        fixture.server().verify();
    }

    @Test
    void rejectsEmptyResponse() {
        var fixture = fixture(0);
        fixture.server().expect(requestTo(org.hamcrest.Matchers.anything()))
                .andRespond(withSuccess("", MediaType.APPLICATION_JSON));

        assertThatThrownBy(() -> fixture.client().fetchPage(1, 10))
                .isInstanceOfSatisfying(
                        KoreaExpresswayApiException.class,
                        exception -> assertThat(exception.errorType())
                                .isEqualTo(
                                        KoreaExpresswayErrorType.EMPTY_RESPONSE
                                )
                );
    }

    @Test
    void classifiesRateLimitAfterBoundedRetry() {
        var fixture = fixture(1);
        fixture.server().expect(
                        times(2),
                        requestTo(org.hamcrest.Matchers.anything())
                )
                .andRespond(withStatus(HttpStatus.TOO_MANY_REQUESTS));

        assertThatThrownBy(() -> fixture.client().fetchPage(1, 10))
                .isInstanceOfSatisfying(
                        KoreaExpresswayApiException.class,
                        exception -> assertThat(exception.errorType())
                                .isEqualTo(
                                        KoreaExpresswayErrorType.RATE_LIMITED
                                )
                );
        assertThat(fixture.retryDelays())
                .containsExactly(Duration.ofMillis(10));
        fixture.server().verify();
    }

    @Test
    void classifiesTimeoutAfterBoundedRetry() {
        var fixture = fixture(1);
        fixture.server().expect(
                        times(2),
                        requestTo(org.hamcrest.Matchers.anything())
                )
                .andRespond(request -> {
                    throw new ResourceAccessException("simulated timeout");
                });

        assertThatThrownBy(() -> fixture.client().fetchPage(1, 10))
                .isInstanceOfSatisfying(
                        KoreaExpresswayApiException.class,
                        exception -> assertThat(exception.errorType())
                                .isEqualTo(
                                        KoreaExpresswayErrorType
                                                .REMOTE_SERVER_ERROR
                                )
                )
                .hasMessageNotContaining("test-key");
        assertThat(fixture.retryDelays())
                .containsExactly(Duration.ofMillis(10));
        fixture.server().verify();
    }

    @Test
    void rejectsMalformedJsonWithoutLeakingApiKey() {
        var fixture = fixture(2);
        fixture.server().expect(requestTo(org.hamcrest.Matchers.anything()))
                .andRespond(withSuccess(
                        "{not-json",
                        MediaType.APPLICATION_JSON
                ));

        assertThatThrownBy(() -> fixture.client().fetchPage(1, 10))
                .isInstanceOfSatisfying(
                        KoreaExpresswayApiException.class,
                        exception -> assertThat(exception.errorType())
                                .isEqualTo(
                                        KoreaExpresswayErrorType
                                                .MALFORMED_RESPONSE
                                )
                )
                .hasMessageNotContaining("test-key");
        assertThat(fixture.retryDelays()).isEmpty();
        fixture.server().verify();
    }

    @Test
    void failsFastWhenApiKeyIsMissing() {
        KoreaExpresswayProperties properties = properties("", 2);
        var client = new KoreaExpresswayApiClient(
                RestClient.builder()
                        .baseUrl(properties.baseUrl().toString())
                        .build(),
                properties,
                duration -> {
                }
        );

        assertThatThrownBy(() -> client.fetchPage(1, 10))
                .isInstanceOfSatisfying(
                        KoreaExpresswayApiException.class,
                        exception -> assertThat(exception.errorType())
                                .isEqualTo(
                                        KoreaExpresswayErrorType
                                                .AUTHENTICATION_FAILED
                                )
                );
    }

    private Fixture fixture(int maxRetries) {
        KoreaExpresswayProperties properties = properties(
                "test-key",
                maxRetries
        );
        RestClient.Builder builder = RestClient.builder()
                .baseUrl(properties.baseUrl().toString());
        MockRestServiceServer server = MockRestServiceServer
                .bindTo(builder)
                .build();
        List<Duration> delays = new ArrayList<>();
        var client = new KoreaExpresswayApiClient(
                builder.build(),
                properties,
                delays::add
        );
        return new Fixture(client, server, delays);
    }

    private KoreaExpresswayProperties properties(
            String apiKey,
            int maxRetries
    ) {
        return new KoreaExpresswayProperties(
                URI.create("https://mock.ex"),
                apiKey,
                Duration.ofSeconds(1),
                Duration.ofSeconds(1),
                100,
                100,
                maxRetries,
                Duration.ofMillis(10),
                200,
                false
        );
    }

    private String successJson(int pageNumber, int pageSize) {
        return """
                {
                  "count": 3,
                  "list": [
                    {
                      "unitName": "서울만남(부산)휴게소",
                      "unitCode": "001",
                      "routeName": "경부선",
                      "routeNo": "0010",
                      "xValue": "127.042514",
                      "yValue": "37.459939",
                      "stdRestCd": "000001",
                      "serviceAreaCode": "A00001"
                    }
                  ],
                  "pageNo": %d,
                  "numOfRows": %d,
                  "pageSize": 1,
                  "message": "인증키가 유효합니다.",
                  "code": "SUCCESS"
                }
                """.formatted(pageNumber, pageSize);
    }

    private record Fixture(
            KoreaExpresswayApiClient client,
            MockRestServiceServer server,
            List<Duration> retryDelays
    ) {
    }
}
