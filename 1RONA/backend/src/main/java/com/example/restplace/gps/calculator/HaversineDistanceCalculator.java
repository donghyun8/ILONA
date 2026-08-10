package com.example.restplace.gps.calculator;

import com.example.restplace.gps.domain.GpsLocation;
import org.springframework.stereotype.Component;

@Component
public class HaversineDistanceCalculator {

    static final double EARTH_RADIUS_METERS = 6_371_000.0;

    public double distanceMeters(GpsLocation from, GpsLocation to) {
        double fromLatitude = Math.toRadians(from.latitude().doubleValue());
        double toLatitude = Math.toRadians(to.latitude().doubleValue());
        double latitudeDelta = toLatitude - fromLatitude;
        double longitudeDelta = Math.toRadians(
                to.longitude().doubleValue() - from.longitude().doubleValue()
        );

        double sinLatitude = Math.sin(latitudeDelta / 2.0);
        double sinLongitude = Math.sin(longitudeDelta / 2.0);
        double haversine = sinLatitude * sinLatitude
                + Math.cos(fromLatitude)
                * Math.cos(toLatitude)
                * sinLongitude
                * sinLongitude;
        double clampedHaversine = Math.clamp(haversine, 0.0, 1.0);
        double centralAngle = 2.0 * Math.atan2(
                Math.sqrt(clampedHaversine),
                Math.sqrt(1.0 - clampedHaversine)
        );

        return EARTH_RADIUS_METERS * centralAngle;
    }
}
