package com.example.restplace.gps.controller;

import com.example.restplace.gps.dto.request.GpsLocationRequest;
import com.example.restplace.gps.service.GpsLocationAcceptance;
import com.example.restplace.gps.service.GpsLocationService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import java.time.Instant;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@WebMvcTest(GpsLocationController.class)
class GpsLocationControllerTest {

    private static final String ENDPOINT = "/api/v1/driving/location";
    private static final Instant RECEIVED_AT =
            Instant.parse("2026-07-29T13:00:05Z");

    @MockitoBean
    private GpsLocationService service;

    @Autowired
    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        when(service.receive(any(GpsLocationRequest.class)))
                .thenReturn(
                        new GpsLocationAcceptance(1, RECEIVED_AT, 0.5)
                );
    }

    @Test
    void acceptsValidRequest() throws Exception {
        mockMvc.perform(validRequest())
                .andExpect(status().isOk())
                .andExpect(content().contentTypeCompatibleWith(MediaType.APPLICATION_JSON))
                .andExpect(jsonPath("$.success").value(true))
                .andExpect(jsonPath("$.data.accepted").value(true))
                .andExpect(jsonPath("$.data.bufferedLocationCount").value(1))
                .andExpect(jsonPath("$.data.receivedAt").exists())
                .andExpect(jsonPath("$.data.deviceClockSkewSeconds").value(0.5))
                .andExpect(jsonPath("$.error").doesNotExist());
    }

    @Test
    void acceptsRequestWithoutOptionalAccuracy() throws Exception {
        assertAccepted("""
                {
                  "latitude": 37.123456,
                  "longitude": 127.123456,
                  "recordedAt": "2026-07-29T22:00:00+09:00"
                }
                """);
    }

    @Test
    void rejectsMissingLatitude() throws Exception {
        assertValidationError("""
                {
                  "longitude": 127.123456,
                  "recordedAt": "2026-07-29T22:00:00+09:00"
                }
                """, "latitude");
    }

    @Test
    void rejectsMissingLongitude() throws Exception {
        assertValidationError("""
                {
                  "latitude": 37.123456,
                  "recordedAt": "2026-07-29T22:00:00+09:00"
                }
                """, "longitude");
    }

    @Test
    void acceptsRequestWithoutDeviceRecordedAt() throws Exception {
        assertAccepted("""
                {
                  "latitude": 37.123456,
                  "longitude": 127.123456
                }
                """);
    }

    @Test
    void acceptsDeviceRecordedAtFarFromServerTime() throws Exception {
        assertAccepted("""
                {
                  "latitude": 37.123456,
                  "longitude": 127.123456,
                  "recordedAt": "1970-01-01T00:00:00Z"
                }
                """);
    }

    @Test
    void acceptsLatitudeAtPositiveBoundary() throws Exception {
        assertAccepted(requestBody("90.0", "127.123456", "8.0"));
    }

    @Test
    void acceptsLatitudeAtNegativeBoundary() throws Exception {
        assertAccepted(requestBody("-90.0", "127.123456", "8.0"));
    }

    @Test
    void rejectsLatitudeAboveMaximum() throws Exception {
        assertValidationError(requestBody("90.000001", "127.123456", "8.0"), "latitude");
    }

    @Test
    void rejectsLatitudeBelowMinimum() throws Exception {
        assertValidationError(requestBody("-90.000001", "127.123456", "8.0"), "latitude");
    }

    @Test
    void acceptsLongitudeAtPositiveBoundary() throws Exception {
        assertAccepted(requestBody("37.123456", "180.0", "8.0"));
    }

    @Test
    void acceptsLongitudeAtNegativeBoundary() throws Exception {
        assertAccepted(requestBody("37.123456", "-180.0", "8.0"));
    }

    @Test
    void rejectsLongitudeAboveMaximum() throws Exception {
        assertValidationError(requestBody("37.123456", "180.000001", "8.0"), "longitude");
    }

    @Test
    void rejectsLongitudeBelowMinimum() throws Exception {
        assertValidationError(requestBody("37.123456", "-180.000001", "8.0"), "longitude");
    }

    @Test
    void rejectsNegativeAccuracy() throws Exception {
        assertValidationError(requestBody("37.123456", "127.123456", "-0.1"), "accuracyMeters");
    }

    @Test
    void rejectsMalformedRecordedAt() throws Exception {
        // 값이 파싱 불가하면 여전히 400이다. details의 key는 Jackson이 보고하는
        // 논리 property 이름이므로 여기서는 key 이름을 고정하지 않는다.
        mockMvc.perform(post(ENDPOINT)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {
                                  "latitude": 37.123456,
                                  "longitude": 127.123456,
                                  "recordedAt": "2026-07-29 22:00:00"
                                }
                                """))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("MALFORMED_REQUEST"));
    }

    @Test
    void rejectsWrongJsonFieldType() throws Exception {
        assertMalformedField("""
                {
                  "latitude": "north",
                  "longitude": 127.123456,
                  "recordedAt": "2026-07-29T22:00:00+09:00"
                }
                """, "latitude");
    }

    @Test
    void rejectsMalformedJson() throws Exception {
        assertMalformedRequest("""
                {
                  "latitude": ,
                  "longitude": 127.123456
                }
                """);
    }

    @Test
    void rejectsUnsupportedHttpMethod() throws Exception {
        mockMvc.perform(get(ENDPOINT))
                .andExpect(status().isMethodNotAllowed())
                .andExpect(jsonPath("$.code").value("METHOD_NOT_ALLOWED"))
                .andExpect(jsonPath("$.message").value("지원하지 않는 HTTP 메서드입니다."));
    }

    @Test
    void returnsNotFoundForUnknownPath() throws Exception {
        mockMvc.perform(get(ENDPOINT + "X"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("NOT_FOUND"))
                .andExpect(jsonPath("$.message").value("요청한 리소스를 찾을 수 없습니다."));
    }

    @Test
    void rejectsUnsupportedContentType() throws Exception {
        mockMvc.perform(post(ENDPOINT)
                        .contentType(MediaType.TEXT_PLAIN)
                        .content("not-json"))
                .andExpect(status().isUnsupportedMediaType())
                .andExpect(jsonPath("$.code").value("UNSUPPORTED_MEDIA_TYPE"))
                .andExpect(jsonPath("$.message").value("지원하지 않는 Content-Type입니다."));
    }

    private org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder validRequest() {
        return post(ENDPOINT)
                .contentType(MediaType.APPLICATION_JSON)
                .content(requestBody("37.123456", "127.123456", "8.0"));
    }

    private void assertAccepted(String body) throws Exception {
        mockMvc.perform(post(ENDPOINT)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.accepted").value(true));
    }

    private void assertValidationError(String body, String field) throws Exception {
        mockMvc.perform(post(ENDPOINT)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("VALIDATION_ERROR"))
                .andExpect(jsonPath("$.details." + field).exists());
    }

    private void assertMalformedRequest(String body) throws Exception {
        mockMvc.perform(post(ENDPOINT)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("MALFORMED_REQUEST"))
                .andExpect(jsonPath("$.details").isEmpty());
    }

    private void assertMalformedField(String body, String field) throws Exception {
        mockMvc.perform(post(ENDPOINT)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("MALFORMED_REQUEST"))
                .andExpect(jsonPath("$.details." + field).value("올바른 JSON 값이 아닙니다."));
    }

    private String requestBody(String latitude, String longitude, String accuracyMeters) {
        return """
                {
                  "latitude": %s,
                  "longitude": %s,
                  "recordedAt": "2026-07-29T22:00:00+09:00",
                  "accuracyMeters": %s
                }
                """.formatted(latitude, longitude, accuracyMeters);
    }
}
