package com.example.restplace.gps.controller;

import com.example.restplace.gps.domain.DrivingState;
import com.example.restplace.gps.domain.DrivingStateUnavailableReason;
import com.example.restplace.gps.service.DrivingStateService;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import java.time.Instant;

import static org.hamcrest.Matchers.nullValue;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@WebMvcTest(GpsDrivingStateController.class)
class GpsDrivingStateControllerTest {

    private static final String ENDPOINT = "/api/v1/driving/state";
    private static final Instant LATEST = Instant.parse("2026-07-29T13:50:00Z");

    @MockitoBean
    private DrivingStateService service;

    @Autowired
    private MockMvc mockMvc;

    @Test
    void returnsReadyStateWithCountsAndExplicitNullReason() throws Exception {
        when(service.currentState()).thenReturn(DrivingState.ready(
                12.5,
                87.3,
                false,
                0.88,
                counts(6, 5, 5, 5, 1, 5, 4, 1),
                4.0,
                4.0,
                LATEST
        ));

        mockMvc.perform(get(ENDPOINT))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(true))
                .andExpect(jsonPath("$.data.state").value("READY"))
                .andExpect(jsonPath("$.data.calculable").value(true))
                .andExpect(jsonPath("$.data.speedMetersPerSecond").value(12.5))
                .andExpect(jsonPath("$.data.speedKilometersPerHour").value(45.0))
                .andExpect(jsonPath("$.data.bearingDegrees").value(87.3))
                .andExpect(jsonPath("$.data.stationary").value(false))
                .andExpect(jsonPath("$.data.confidence").value(0.88))
                .andExpect(jsonPath("$.data.observedPointCount").value(6))
                .andExpect(jsonPath("$.data.validPointCount").value(5))
                .andExpect(jsonPath("$.data.requiredPointCount").value(5))
                .andExpect(jsonPath("$.data.observationSeconds").value(4.0))
                .andExpect(jsonPath("$.data.requiredObservationSeconds").value(4.0))
                .andExpect(jsonPath("$.data.candidateSegmentCount").value(5))
                .andExpect(jsonPath("$.data.unavailableReason").hasJsonPath())
                .andExpect(jsonPath("$.data.unavailableReason").value(nullValue()))
                .andExpect(jsonPath("$.error").hasJsonPath())
                .andExpect(jsonPath("$.error").value(nullValue()));
    }

    @Test
    void collectingStateContainsExplicitNullCalculatedFields() throws Exception {
        when(service.currentState()).thenReturn(DrivingState.collecting(
                DrivingStateUnavailableReason.INSUFFICIENT_POINTS,
                counts(2, 2, 5, 2, 0, 1, 1, 0),
                1.0,
                4.0,
                LATEST
        ));

        mockMvc.perform(get(ENDPOINT))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.state").value("COLLECTING"))
                .andExpect(jsonPath("$.data.calculable").value(false))
                .andExpect(jsonPath("$.data.speedMetersPerSecond").hasJsonPath())
                .andExpect(jsonPath("$.data.speedMetersPerSecond").value(nullValue()))
                .andExpect(jsonPath("$.data.speedKilometersPerHour").hasJsonPath())
                .andExpect(jsonPath("$.data.speedKilometersPerHour").value(nullValue()))
                .andExpect(jsonPath("$.data.bearingDegrees").hasJsonPath())
                .andExpect(jsonPath("$.data.bearingDegrees").value(nullValue()))
                .andExpect(jsonPath("$.data.stationary").hasJsonPath())
                .andExpect(jsonPath("$.data.stationary").value(nullValue()))
                .andExpect(jsonPath("$.data.confidence").hasJsonPath())
                .andExpect(jsonPath("$.data.confidence").value(nullValue()))
                .andExpect(jsonPath("$.data.unavailableReason")
                        .value("INSUFFICIENT_POINTS"));
    }

    @Test
    void readyStateCanHaveExplicitNullBearing() throws Exception {
        when(service.currentState()).thenReturn(DrivingState.ready(
                2.0,
                null,
                false,
                0.75,
                counts(5, 5, 5, 5, 0, 4, 4, 0),
                4.0,
                4.0,
                LATEST
        ));

        mockMvc.perform(get(ENDPOINT))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.state").value("READY"))
                .andExpect(jsonPath("$.data.bearingDegrees").hasJsonPath())
                .andExpect(jsonPath("$.data.bearingDegrees").value(nullValue()));
    }

    @Test
    void unsupportedMethodUsesCommonErrorResponse() throws Exception {
        mockMvc.perform(post(ENDPOINT))
                .andExpect(status().isMethodNotAllowed())
                .andExpect(jsonPath("$.code").value("METHOD_NOT_ALLOWED"));
    }

    @Test
    void unknownPathRemainsNotFound() throws Exception {
        mockMvc.perform(get(ENDPOINT + "X"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("NOT_FOUND"));
    }

    private DrivingState.Counts counts(
            int observed,
            int valid,
            int required,
            int usedPoints,
            int ignoredPoints,
            int candidates,
            int usedSegments,
            int ignoredSegments
    ) {
        return new DrivingState.Counts(
                observed,
                valid,
                required,
                usedPoints,
                ignoredPoints,
                candidates,
                usedSegments,
                ignoredSegments
        );
    }
}
