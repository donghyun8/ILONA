package com.example.restplace.gps.calculator;

import com.example.restplace.gps.domain.GpsSegment;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.OptionalDouble;

@Component
public class MedianSpeedCalculator {

    public OptionalDouble medianMetersPerSecond(List<GpsSegment> segments) {
        if (segments.isEmpty()) {
            return OptionalDouble.empty();
        }

        double[] speeds = segments.stream()
                .mapToDouble(GpsSegment::speedMetersPerSecond)
                .sorted()
                .toArray();
        int middle = speeds.length / 2;
        if (speeds.length % 2 == 1) {
            return OptionalDouble.of(speeds[middle]);
        }
        return OptionalDouble.of((speeds[middle - 1] + speeds[middle]) / 2.0);
    }
}
