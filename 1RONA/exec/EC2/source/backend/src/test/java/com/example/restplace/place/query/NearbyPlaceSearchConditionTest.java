package com.example.restplace.place.query;

import com.example.restplace.place.domain.PlaceCategory;
import org.junit.jupiter.api.Test;

import java.util.Arrays;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class NearbyPlaceSearchConditionTest {

    @Test
    void acceptsCoordinateBoundariesAndMaximumLimits() {
        var condition = new NearbyPlaceSearchCondition(
                90.0,
                -180.0,
                NearbyPlaceSearchCondition.MAX_RADIUS_METERS,
                NearbyPlaceSearchCondition.MAX_LIMIT,
                List.of(PlaceCategory.REST_AREA)
        );

        assertThat(condition.latitude()).isEqualTo(90.0);
        assertThat(condition.longitude()).isEqualTo(-180.0);
    }

    @Test
    void rejectsLatitudeOutsideRange() {
        assertThatThrownBy(() -> condition(90.0001, 127.0, 1_000, 10))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("latitude");
        assertThatThrownBy(() -> condition(-90.0001, 127.0, 1_000, 10))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("latitude");
    }

    @Test
    void rejectsLongitudeOutsideRange() {
        assertThatThrownBy(() -> condition(37.0, 180.0001, 1_000, 10))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("longitude");
        assertThatThrownBy(() -> condition(37.0, -180.0001, 1_000, 10))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("longitude");
    }

    @Test
    void rejectsSeoulCoordinatesWhenLatitudeAndLongitudeAreSwapped() {
        assertThatThrownBy(() -> condition(
                126.9780,
                37.5665,
                1_000,
                10
        )).isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("latitude");
    }

    @Test
    void rejectsNonFiniteCoordinates() {
        assertThatThrownBy(() -> condition(
                Double.NaN,
                127.0,
                1_000,
                10
        )).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> condition(
                37.0,
                Double.POSITIVE_INFINITY,
                1_000,
                10
        )).isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void rejectsInvalidRadius() {
        assertThatThrownBy(() -> condition(37.0, 127.0, 0, 10))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("radiusMeters");
        assertThatThrownBy(() -> condition(
                37.0,
                127.0,
                NearbyPlaceSearchCondition.MAX_RADIUS_METERS + 1,
                10
        )).isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("radiusMeters");
    }

    @Test
    void rejectsLimitOutsideRange() {
        assertThatThrownBy(() -> condition(37.0, 127.0, 1_000, 0))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("limit");
        assertThatThrownBy(() -> condition(
                37.0,
                127.0,
                1_000,
                NearbyPlaceSearchCondition.MAX_LIMIT + 1
        )).isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("limit");
    }

    @Test
    void normalizesNullAndEmptyCategoryFilters() {
        var nullCategories = new NearbyPlaceSearchCondition(
                37.0,
                127.0,
                1_000,
                10,
                null
        );
        var emptyCategories = condition(37.0, 127.0, 1_000, 10);

        assertThat(nullCategories.categories()).isEmpty();
        assertThat(emptyCategories.categories()).isEmpty();
        assertThat(nullCategories.hasCategoryFilter()).isFalse();
    }

    @Test
    void removesDuplicateCategoryFiltersAndReturnsImmutableList() {
        var condition = new NearbyPlaceSearchCondition(
                37.0,
                127.0,
                1_000,
                10,
                List.of(
                        PlaceCategory.REST_AREA,
                        PlaceCategory.REST_AREA,
                        PlaceCategory.CAFE
                )
        );

        assertThat(condition.categories())
                .containsExactly(PlaceCategory.REST_AREA, PlaceCategory.CAFE);
        assertThatThrownBy(
                () -> condition.categories().add(PlaceCategory.PARKING)
        ).isInstanceOf(UnsupportedOperationException.class);
    }

    @Test
    void rejectsNullCategoryElement() {
        assertThatThrownBy(() -> new NearbyPlaceSearchCondition(
                37.0,
                127.0,
                1_000,
                10,
                Arrays.asList(PlaceCategory.CAFE, null)
        )).isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("categories must not contain null");
    }

    @Test
    void preservesOrderWhenAllCategoriesAreValid() {
        var condition = new NearbyPlaceSearchCondition(
                37.0,
                127.0,
                1_000,
                10,
                List.of(
                        PlaceCategory.CAFE,
                        PlaceCategory.REST_AREA,
                        PlaceCategory.PARKING
                )
        );

        assertThat(condition.categories()).containsExactly(
                PlaceCategory.CAFE,
                PlaceCategory.REST_AREA,
                PlaceCategory.PARKING
        );
    }

    private NearbyPlaceSearchCondition condition(
            double latitude,
            double longitude,
            double radiusMeters,
            int limit
    ) {
        return new NearbyPlaceSearchCondition(
                latitude,
                longitude,
                radiusMeters,
                limit,
                List.of()
        );
    }
}
