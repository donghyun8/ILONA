package com.example.restplace.gps.policy;

import com.example.restplace.gps.config.GpsProperties;
import com.example.restplace.gps.domain.GpsLocation;
import org.springframework.stereotype.Component;

@Component
public class GpsQualityPolicy {

    private final GpsProperties properties;

    public GpsQualityPolicy(GpsProperties properties) {
        this.properties = properties;
    }

    public boolean isUsable(GpsLocation location) {
        return location.accuracyMeters() == null
                || location.accuracyMeters().doubleValue()
                <= properties.maxAccuracyMeters();
    }
}
