package com.example.restplace.routing.domain;

import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class RouteDomainModelTest {

    @Test
    void acceptsBoundaryCoordinatesAndRejectsInvalidCoordinates() {
        assertThat(new RouteOrigin(-90.0, -180.0).latitude())
                .isEqualTo(-90.0);
        assertThat(new RouteDestination("1", 90.0, 180.0).longitude())
                .isEqualTo(180.0);

        assertThatThrownBy(() -> new RouteOrigin(Double.NaN, 127.0))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> new RouteOrigin(37.0, Double.POSITIVE_INFINITY))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> new RouteDestination("1", 90.1, 127.0))
                .isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> new RouteDestination("1", 37.0, -180.1))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void destinationRequiresNonBlankKey() {
        assertThatThrownBy(() ->
                new RouteDestination(" ", 37.0, 127.0)
        ).isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void routeBatchRejectsDuplicateKeysAndKeepsImmutableResults() {
        RouteEstimate estimate = RouteEstimate.success("1", 100, 10);
        List<RouteEstimate> source = new ArrayList<>(List.of(estimate));
        RouteBatchResult result = new RouteBatchResult(source);
        source.clear();

        assertThat(result.estimates()).containsExactly(estimate);
        assertThatThrownBy(() -> result.estimates().clear())
                .isInstanceOf(UnsupportedOperationException.class);
        assertThatThrownBy(() -> new RouteBatchResult(List.of(
                estimate,
                RouteEstimate.failed("1", null, "MISSING")
        ))).isInstanceOf(IllegalArgumentException.class);
    }
}
