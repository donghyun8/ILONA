package com.example.restplace.place.query;

import com.example.restplace.place.domain.PlaceCategory;
import org.junit.jupiter.api.Test;

import java.time.Instant;

import static org.assertj.core.api.Assertions.assertThatThrownBy;

class NearbyPlaceTest {

    @Test
    void rejectsNegativeOrNonFiniteDistance() {
        assertThatThrownBy(() -> place(-0.1))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> place(Double.NaN))
                .isInstanceOf(IllegalArgumentException.class);
    }

    private NearbyPlace place(double distanceMeters) {
        return new NearbyPlace(
                1L,
                "TEST",
                "place-1",
                "테스트 장소",
                PlaceCategory.REST_AREA,
                37.0,
                127.0,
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
