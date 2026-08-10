package com.example.restplace.recommendation.controller;

import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.recommendation.candidate.domain.DirectionBand;
import com.example.restplace.recommendation.domain.DrivingRecommendationResult;
import com.example.restplace.recommendation.domain.RecommendationStatus;
import com.example.restplace.recommendation.domain.RecommendationView;
import com.example.restplace.recommendation.domain.RecommendedPlace;
import com.example.restplace.recommendation.exception.RoutingFailureType;
import com.example.restplace.recommendation.exception.RoutingUnavailableException;
import com.example.restplace.recommendation.service.DrivingRecommendationQueryService;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.webmvc.test.autoconfigure.WebMvcTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

import java.time.Instant;
import java.util.List;

import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.containsString;
import static org.hamcrest.Matchers.not;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@WebMvcTest(DrivingRecommendationController.class)
class DrivingRecommendationControllerTest {

    private static final String ENDPOINT =
            "/api/v1/driving/recommendations";
    private static final Instant GENERATED_AT =
            Instant.parse("2026-07-30T05:00:00Z");

    @MockitoBean
    private DrivingRecommendationQueryService service;

    @Autowired
    private MockMvc mockMvc;

    @Test
    void readyReturnsRankedRecommendationAndEtaFields() throws Exception {
        when(service.currentView()).thenReturn(RecommendationView.computed(readyResult()));

        mockMvc.perform(get(ENDPOINT))
                .andExpect(status().isOk())
                .andExpect(content().contentTypeCompatibleWith(
                        MediaType.APPLICATION_JSON
                ))
                .andExpect(jsonPath("$.status").value("READY"))
                .andExpect(jsonPath("$.recommendations", hasSize(1)))
                .andExpect(jsonPath("$.recommendations[0].rank").value(1))
                .andExpect(jsonPath("$.recommendations[0].roadDistanceMeters")
                        .value(3_845))
                .andExpect(jsonPath("$.recommendations[0].etaSeconds")
                        .value(682))
                .andExpect(jsonPath("$.recommendations[0].etaMinutes")
                        .value(12));
    }

    @Test
    void allNormalEmptyStatusesReturnHttp200AndEmptyList() throws Exception {
        for (RecommendationStatus status : List.of(
                RecommendationStatus.NO_LOCATION,
                RecommendationStatus.NO_CANDIDATES,
                RecommendationStatus.NO_ROUTABLE_CANDIDATES
        )) {
            when(service.currentView())
                    .thenReturn(RecommendationView.computed(emptyResult(status)));

            mockMvc.perform(get(ENDPOINT))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.status").value(status.name()))
                    .andExpect(jsonPath("$.recommendations", hasSize(0)));
        }
    }

    @Test
    void routingUnavailableUsesSafeCommon503Contract() throws Exception {
        when(service.currentView()).thenThrow(new RoutingUnavailableException(
                RoutingFailureType.TEMPORARY
        ));

        mockMvc.perform(get(ENDPOINT))
                .andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.code").value("ROUTING_UNAVAILABLE"))
                .andExpect(jsonPath("$.message").value(
                        "경로 정보를 일시적으로 조회할 수 없습니다."
                ))
                .andExpect(jsonPath("$.details").isMap())
                .andExpect(content().string(not(containsString("Kakao"))))
                .andExpect(content().string(not(containsString("api-key"))))
                .andExpect(content().string(not(containsString("TIMEOUT"))));
    }

    @Test
    void postMethodUsesExistingMethodNotAllowedContract() throws Exception {
        mockMvc.perform(post(ENDPOINT))
                .andExpect(status().isMethodNotAllowed())
                .andExpect(jsonPath("$.code").value("METHOD_NOT_ALLOWED"));
    }

    @Test
    void unknownRecommendationPathUsesExistingNotFoundContract()
            throws Exception {
        mockMvc.perform(get(ENDPOINT + "/unknown"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("NOT_FOUND"));
    }

    @Test
    void exposesSnapshotFreshnessFieldsForPrecomputedResult() throws Exception {
        when(service.currentView()).thenReturn(new RecommendationView(
                readyResult(),
                true,
                1_500L,
                false
        ));

        mockMvc.perform(get(ENDPOINT))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.cached").value(true))
                .andExpect(jsonPath("$.snapshotAgeMillis").value(1_500))
                .andExpect(jsonPath("$.stale").value(false))
                .andExpect(jsonPath("$.generatedAt")
                        .value("2026-07-30T05:00:00Z"));
    }

    @Test
    void marksStaleSnapshotSoClientsCanDecide() throws Exception {
        when(service.currentView()).thenReturn(new RecommendationView(
                readyResult(),
                true,
                20_000L,
                true
        ));

        mockMvc.perform(get(ENDPOINT))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.stale").value(true))
                .andExpect(jsonPath("$.snapshotAgeMillis").value(20_000));
    }

    @Test
    void freshlyComputedResultIsNotMarkedCached() throws Exception {
        when(service.currentView())
                .thenReturn(RecommendationView.computed(readyResult()));

        mockMvc.perform(get(ENDPOINT))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.cached").value(false))
                .andExpect(jsonPath("$.snapshotAgeMillis").value(0))
                .andExpect(jsonPath("$.stale").value(false));
    }

    private DrivingRecommendationResult readyResult() {
        return new DrivingRecommendationResult(
                RecommendationStatus.READY,
                GENERATED_AT,
                true,
                true,
                7,
                5,
                5,
                4,
                1,
                List.of(new RecommendedPlace(
                        1,
                        1,
                        "서울만남(부산)휴게소",
                        PlaceCategory.REST_AREA,
                        "KOREA_EXPRESSWAY",
                        37.45994,
                        127.04251,
                        1_250.4,
                        3_845,
                        682,
                        12,
                        DirectionBand.FORWARD,
                        List.of(
                                "자동차로 약 12분 거리",
                                "현재 진행 방향과 가까움",
                                "한국도로공사 공식 휴게소"
                        )
                ))
        );
    }

    private DrivingRecommendationResult emptyResult(
            RecommendationStatus status
    ) {
        return new DrivingRecommendationResult(
                status,
                GENERATED_AT,
                false,
                false,
                0,
                0,
                0,
                0,
                0,
                List.of()
        );
    }
}
