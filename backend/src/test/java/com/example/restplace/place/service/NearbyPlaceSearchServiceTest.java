package com.example.restplace.place.service;

import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.place.mapper.PlaceMapper;
import com.example.restplace.place.query.NearbyPlace;
import com.example.restplace.place.query.NearbyPlaceSearchCondition;
import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatNullPointerException;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class NearbyPlaceSearchServiceTest {

    @Test
    void returnsMapperResultsWithoutChangingOrder() {
        PlaceMapper mapper = mock(PlaceMapper.class);
        NearbyPlaceSearchService service = new NearbyPlaceSearchService(mapper);
        NearbyPlaceSearchCondition condition = condition();
        List<NearbyPlace> mapped = List.of(place(1, 100), place(2, 500));
        when(mapper.findNearby(condition)).thenReturn(mapped);

        List<NearbyPlace> result = service.findNearby(condition);

        assertThat(result).containsExactlyElementsOf(mapped);
        verify(mapper).findNearby(condition);
    }

    @Test
    void rejectsNullConditionBeforeCallingMapper() {
        NearbyPlaceSearchService service =
                new NearbyPlaceSearchService(mock(PlaceMapper.class));

        assertThatNullPointerException()
                .isThrownBy(() -> service.findNearby(null))
                .withMessage("condition must not be null.");
    }

    private NearbyPlaceSearchCondition condition() {
        return new NearbyPlaceSearchCondition(
                37.5665,
                126.9780,
                1_000,
                10,
                List.of()
        );
    }

    private NearbyPlace place(long id, double distanceMeters) {
        return new NearbyPlace(
                id,
                "TEST",
                "place-" + id,
                "테스트 장소 " + id,
                PlaceCategory.REST_AREA,
                37.5665,
                126.9780,
                null,
                null,
                null,
                false,
                true,
                false,
                true,
                Instant.EPOCH,
                Instant.EPOCH,
                distanceMeters
        );
    }
}
