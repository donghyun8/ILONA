package com.example.restplace.routing.adapter.kakao;

import com.example.restplace.routing.adapter.kakao.dto.KakaoMobilityRouteRequest;
import com.example.restplace.routing.adapter.kakao.exception.KakaoRoutingErrorType;
import com.example.restplace.routing.adapter.kakao.exception.KakaoRoutingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpHandler;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class KakaoMobilityRouteClientSocketTest {

    private static final String TEST_API_KEY = "socket-routing-test-key";

    private HttpServer server;

    @AfterEach
    void stopServer() {
        if (server != null) {
            server.stop(0);
        }
    }

    @Test
    void postsJsonWithAuthorizationAndCoordinateOrder() throws Exception {
        AtomicReference<String> authorization = new AtomicReference<>();
        AtomicReference<String> contentType = new AtomicReference<>();
        AtomicReference<String> method = new AtomicReference<>();
        AtomicReference<String> body = new AtomicReference<>();
        startServer(exchange -> {
            authorization.set(exchange.getRequestHeaders().getFirst(
                    "Authorization"
            ));
            contentType.set(exchange.getRequestHeaders().getFirst(
                    "Content-Type"
            ));
            method.set(exchange.getRequestMethod());
            body.set(new String(
                    exchange.getRequestBody().readAllBytes(),
                    StandardCharsets.UTF_8
            ));
            respond(exchange, 200, successJson());
        });

        var response = client(Duration.ofSeconds(1), TEST_API_KEY)
                .calculateRoutes(request());

        assertThat(response.routes()).hasSize(2);
        assertThat(method).hasValue("POST");
        assertThat(authorization).hasValue("KakaoAK " + TEST_API_KEY);
        assertThat(contentType.get()).startsWith("application/json");

        JsonNode json = new ObjectMapper().readTree(body.get());
        assertThat(json.at("/origin/x").asDouble()).isEqualTo(127.1);
        assertThat(json.at("/origin/y").asDouble()).isEqualTo(37.1);
        assertThat(json.at("/destinations/0/x").asDouble())
                .isEqualTo(127.2);
        assertThat(json.at("/destinations/0/y").asDouble())
                .isEqualTo(37.2);
        assertThat(json.at("/destinations/0/key").asText()).isEqualTo("1");
    }

    @ParameterizedTest
    @CsvSource({
            "400, INVALID_REQUEST",
            "401, AUTHENTICATION_FAILED",
            "403, AUTHENTICATION_FAILED",
            "429, RATE_LIMITED",
            "500, REMOTE_SERVER_ERROR"
    })
    void mapsRepresentativeHttpErrorsWithoutRetry(
            int status,
            KakaoRoutingErrorType expected
    ) throws IOException {
        AtomicInteger requestCount = new AtomicInteger();
        startServer(exchange -> {
            requestCount.incrementAndGet();
            respond(exchange, status, "{}");
        });

        assertThatThrownBy(() ->
                client(Duration.ofSeconds(1), TEST_API_KEY)
                        .calculateRoutes(request())
        ).isInstanceOfSatisfying(
                KakaoRoutingException.class,
                exception -> assertThat(exception.errorType())
                        .isEqualTo(expected)
        ).hasMessageNotContaining(TEST_API_KEY);
        assertThat(requestCount).hasValue(1);
    }

    @Test
    void failsFastWhenApiKeyIsMissingWithoutCallingServer()
            throws IOException {
        AtomicInteger requestCount = new AtomicInteger();
        startServer(exchange -> {
            requestCount.incrementAndGet();
            respond(exchange, 200, successJson());
        });

        assertThatThrownBy(() ->
                client(Duration.ofSeconds(1), "")
                        .calculateRoutes(request())
        ).isInstanceOfSatisfying(
                KakaoRoutingException.class,
                exception -> assertThat(exception.errorType())
                        .isEqualTo(KakaoRoutingErrorType.MISSING_API_KEY)
        );
        assertThat(requestCount).hasValue(0);
    }

    @Test
    void mapsReadTimeoutWithoutRetry() throws IOException {
        AtomicInteger requestCount = new AtomicInteger();
        startServer(exchange -> {
            requestCount.incrementAndGet();
            try {
                Thread.sleep(250);
                respond(exchange, 200, successJson());
            } catch (InterruptedException exception) {
                Thread.currentThread().interrupt();
            } catch (IOException ignored) {
                // The timed-out client closes the connection.
            }
        });

        assertThatThrownBy(() ->
                client(Duration.ofMillis(50), TEST_API_KEY)
                        .calculateRoutes(request())
        ).isInstanceOfSatisfying(
                KakaoRoutingException.class,
                exception -> assertThat(exception.errorType())
                        .isEqualTo(KakaoRoutingErrorType.TIMEOUT)
        );
        assertThat(requestCount).hasValue(1);
    }

    @Test
    void mapsMalformedJsonWithoutLeakingApiKey() throws IOException {
        startServer(exchange -> respond(exchange, 200, "{not-json"));

        assertThatThrownBy(() ->
                client(Duration.ofSeconds(1), TEST_API_KEY)
                        .calculateRoutes(request())
        ).isInstanceOfSatisfying(
                KakaoRoutingException.class,
                exception -> assertThat(exception.errorType())
                        .isEqualTo(KakaoRoutingErrorType.MALFORMED_RESPONSE)
        ).hasMessageNotContaining(TEST_API_KEY);
    }

    private void startServer(HttpHandler handler) throws IOException {
        server = HttpServer.create(
                new InetSocketAddress("127.0.0.1", 0),
                0
        );
        server.createContext(
                KakaoMobilityRouteClient.MULTI_DESTINATION_PATH,
                handler
        );
        server.start();
    }

    private KakaoMobilityRouteClient client(
            Duration readTimeout,
            String apiKey
    ) {
        var properties = new KakaoMobilityRoutingProperties(
                URI.create(
                        "http://127.0.0.1:" + server.getAddress().getPort()
                ),
                apiKey,
                Duration.ofSeconds(1),
                readTimeout,
                5,
                5_000,
                KakaoRoutingPriority.TIME
        );
        var configuration = new KakaoMobilityRoutingConfiguration();
        return new KakaoMobilityRouteClient(
                configuration.kakaoMobilityRestClient(properties),
                properties
        );
    }

    private KakaoMobilityRouteRequest request() {
        return new KakaoMobilityRouteRequest(
                new KakaoMobilityRouteRequest.Coordinate(127.1, 37.1),
                List.of(
                        new KakaoMobilityRouteRequest.Destination(
                                127.2,
                                37.2,
                                "1"
                        ),
                        new KakaoMobilityRouteRequest.Destination(
                                127.3,
                                37.3,
                                "2"
                        )
                ),
                5_000,
                "TIME"
        );
    }

    private void respond(
            HttpExchange exchange,
            int status,
            String body
    ) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set(
                "Content-Type",
                "application/json; charset=UTF-8"
        );
        exchange.sendResponseHeaders(status, bytes.length);
        exchange.getResponseBody().write(bytes);
        exchange.close();
    }

    private String successJson() {
        return """
                {
                  "trans_id": "test-transaction",
                  "routes": [
                    {
                      "result_code": 0,
                      "result_msg": "길찾기 성공",
                      "key": "2",
                      "summary": {
                        "distance": 2000,
                        "duration": 200
                      }
                    },
                    {
                      "result_code": 0,
                      "result_msg": "길찾기 성공",
                      "key": "1",
                      "summary": {
                        "distance": 1000,
                        "duration": 100
                      }
                    }
                  ]
                }
                """;
    }
}
