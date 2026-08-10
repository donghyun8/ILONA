package com.example.restplace;

import com.example.restplace.place.mapper.PlaceMapper;
import com.example.restplace.place.mapper.PlaceUpsertMapper;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.health.actuate.endpoint.HealthEndpoint;
import org.springframework.boot.health.contributor.Status;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.bean.override.mockito.MockitoBean;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest(properties = {
        "spring.autoconfigure.exclude=org.springframework.boot.jdbc.autoconfigure.DataSourceAutoConfiguration"
})
class RestPlaceApplicationTests {

    @MockitoBean
    private PlaceMapper placeMapper;

    @MockitoBean
    private PlaceUpsertMapper placeUpsertMapper;

    @Autowired
    private HealthEndpoint healthEndpoint;

    @Test
    void contextLoadsWithUpHealthStatus() {
        assertThat(healthEndpoint.health().getStatus()).isEqualTo(Status.UP);
    }
}
