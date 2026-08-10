package com.example.restplace.gps.calculator;

import com.example.restplace.gps.domain.GpsLocation;
import org.springframework.stereotype.Component;

@Component
public class BearingCalculator {

    public double bearingDegrees(GpsLocation from, GpsLocation to) {
        return bearingDegrees(
                from.latitude().doubleValue(),
                from.longitude().doubleValue(),
                to.latitude().doubleValue(),
                to.longitude().doubleValue()
        );
    }

    public double bearingDegrees(
            double fromLatitudeDegrees,
            double fromLongitudeDegrees,
            double toLatitudeDegrees,
            double toLongitudeDegrees
    ) {
        double fromLatitude = Math.toRadians(fromLatitudeDegrees);
        double toLatitude = Math.toRadians(toLatitudeDegrees);
        double longitudeDelta = Math.toRadians(
                toLongitudeDegrees - fromLongitudeDegrees
        );

        double y = Math.sin(longitudeDelta) * Math.cos(toLatitude);
        double x = Math.cos(fromLatitude) * Math.sin(toLatitude)
                - Math.sin(fromLatitude)
                * Math.cos(toLatitude)
                * Math.cos(longitudeDelta);
        double degrees = Math.toDegrees(Math.atan2(y, x));

        return (degrees + 360.0) % 360.0;
    }
}
