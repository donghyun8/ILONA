package com.example.restplace.place.external.koreaexpressway;

import com.example.restplace.place.external.koreaexpressway.exception.KoreaExpresswayApiException;
import com.example.restplace.place.external.koreaexpressway.exception.KoreaExpresswayErrorType;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpHandler;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class KoreaExpresswayApiClientSocketTest {

    private static final String TEST_API_KEY = "socket-test-api-key";

    private HttpServer server;

    @AfterEach
    void stopServer() {
        if (server != null) {
            server.stop(0);
        }
    }

    @Test
    void parsesApplicationJsonThroughRealSocket() throws IOException {
        startServer(exchange -> respond(
                exchange,
                200,
                "application/json; charset=UTF-8",
                successJson()
        ));

        var fixture = fixture(Duration.ofSeconds(1), 0);

        assertThat(fixture.client().fetchPage(1, 10).list()).hasSize(1);
        assertThat(fixture.retryDelays()).isEmpty();
    }

    @Test
    void rejectsJsonBodyWithUntrustedContentType() throws IOException {
        startServer(exchange -> respond(
                exchange,
                200,
                "text/plain; charset=UTF-8",
                successJson()
        ));

        var fixture = fixture(Duration.ofSeconds(1), 0);

        assertThatThrownBy(() -> fixture.client().fetchPage(1, 10))
                .isInstanceOfSatisfying(
                        KoreaExpresswayApiException.class,
                        exception -> assertThat(exception.errorType())
                                .isEqualTo(
                                        KoreaExpresswayErrorType
                                                .MALFORMED_RESPONSE
                                )
                );
    }

    @Test
    void readTimeoutsWhenServerDelaysResponse() throws IOException {
        startServer(exchange -> {
            try {
                Thread.sleep(250);
                respond(
                        exchange,
                        200,
                        "application/json",
                        successJson()
                );
            } catch (InterruptedException exception) {
                Thread.currentThread().interrupt();
            } catch (IOException ignored) {
                // The client is expected to close the timed-out connection.
            }
        });

        var fixture = fixture(Duration.ofMillis(50), 0);

        assertThatThrownBy(() -> fixture.client().fetchPage(1, 10))
                .isInstanceOfSatisfying(
                        KoreaExpresswayApiException.class,
                        exception -> assertThat(exception.errorType())
                                .isEqualTo(
                                        KoreaExpresswayErrorType
                                                .REMOTE_SERVER_ERROR
                                )
                );
    }

    @Test
    void honorsRetryAfterOnRateLimitThroughRealSocket()
            throws IOException {
        AtomicInteger requests = new AtomicInteger();
        startServer(exchange -> {
            if (requests.incrementAndGet() == 1) {
                exchange.getResponseHeaders().set("Retry-After", "2");
                respond(exchange, 429, "application/json", "{}");
                return;
            }
            respond(
                    exchange,
                    200,
                    "application/json",
                    successJson()
            );
        });

        var fixture = fixture(Duration.ofSeconds(1), 1);

        assertThat(fixture.client().fetchPage(1, 10).code())
                .isEqualTo("SUCCESS");
        assertThat(requests).hasValue(2);
        assertThat(fixture.retryDelays())
                .containsExactly(Duration.ofSeconds(2));
    }

    @Test
    void retriesServerErrorOnlyToConfiguredLimit() throws IOException {
        AtomicInteger requests = new AtomicInteger();
        startServer(exchange -> {
            requests.incrementAndGet();
            respond(exchange, 500, "application/json", "{}");
        });

        var fixture = fixture(Duration.ofSeconds(1), 2);

        assertThatThrownBy(() -> fixture.client().fetchPage(1, 10))
                .isInstanceOfSatisfying(
                        KoreaExpresswayApiException.class,
                        exception -> assertThat(exception.errorType())
                                .isEqualTo(
                                        KoreaExpresswayErrorType
                                                .REMOTE_SERVER_ERROR
                                )
                );
        assertThat(requests).hasValue(3);
        assertThat(fixture.retryDelays()).containsExactly(
                Duration.ofMillis(10),
                Duration.ofMillis(20)
        );
    }

    @Test
    void rejectsMalformedJsonThroughRealSocket() throws IOException {
        startServer(exchange -> respond(
                exchange,
                200,
                "application/json",
                "{not-json"
        ));

        var fixture = fixture(Duration.ofSeconds(1), 0);

        assertThatThrownBy(() -> fixture.client().fetchPage(1, 10))
                .isInstanceOfSatisfying(
                        KoreaExpresswayApiException.class,
                        exception -> assertThat(exception.errorType())
                                .isEqualTo(
                                        KoreaExpresswayErrorType
                                                .MALFORMED_RESPONSE
                                )
                )
                .hasMessageNotContaining(TEST_API_KEY);
    }

    @Test
    void sendsKeyInRequestButNeverExposesItInFailure()
            throws IOException {
        AtomicReference<String> query = new AtomicReference<>();
        startServer(exchange -> {
            query.set(exchange.getRequestURI().getRawQuery());
            respond(exchange, 401, "application/json", "{}");
        });

        var fixture = fixture(Duration.ofSeconds(1), 0);

        assertThatThrownBy(() -> fixture.client().fetchPage(1, 10))
                .isInstanceOf(KoreaExpresswayApiException.class)
                .hasMessageNotContaining(TEST_API_KEY);
        assertThat(query.get()).contains("key=" + TEST_API_KEY);
    }

    private void startServer(HttpHandler handler) throws IOException {
        server = HttpServer.create(
                new InetSocketAddress("127.0.0.1", 0),
                0
        );
        server.createContext(
                KoreaExpresswayApiClient.REST_AREA_PATH,
                handler
        );
        server.start();
    }

    private Fixture fixture(Duration readTimeout, int maxRetries) {
        KoreaExpresswayProperties properties =
                new KoreaExpresswayProperties(
                        URI.create(
                                "http://127.0.0.1:"
                                        + server.getAddress().getPort()
                        ),
                        TEST_API_KEY,
                        Duration.ofSeconds(1),
                        readTimeout,
                        10,
                        10,
                        maxRetries,
                        Duration.ofMillis(10),
                        10,
                        false
                );
        var configuration = new KoreaExpresswayConfiguration();
        List<Duration> delays = new ArrayList<>();
        var client = new KoreaExpresswayApiClient(
                configuration.koreaExpresswayRestClient(properties),
                properties,
                delays::add
        );
        return new Fixture(client, delays);
    }

    private void respond(
            HttpExchange exchange,
            int status,
            String contentType,
            String body
    ) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", contentType);
        exchange.sendResponseHeaders(status, bytes.length);
        exchange.getResponseBody().write(bytes);
        exchange.close();
    }

    private String successJson() {
        return """
                {
                  "count": 1,
                  "list": [{
                    "unitName": "서울만남(부산)휴게소",
                    "unitCode": "001",
                    "routeName": "경부선",
                    "routeNo": "0010",
                    "xValue": "127.042514",
                    "yValue": "37.459939",
                    "stdRestCd": "000001",
                    "serviceAreaCode": "A00001"
                  }],
                  "pageNo": 1,
                  "numOfRows": 10,
                  "pageSize": 1,
                  "message": "정상",
                  "code": "SUCCESS"
                }
                """;
    }

    private record Fixture(
            KoreaExpresswayApiClient client,
            List<Duration> retryDelays
    ) {
    }
}
