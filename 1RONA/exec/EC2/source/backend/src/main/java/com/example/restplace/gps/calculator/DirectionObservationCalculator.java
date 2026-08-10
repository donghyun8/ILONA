package com.example.restplace.gps.calculator;

import com.example.restplace.gps.config.GpsProperties;
import com.example.restplace.gps.domain.GpsLocation;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;

@Component
public class DirectionObservationCalculator {

    private final HaversineDistanceCalculator distanceCalculator;
    private final BearingCalculator bearingCalculator;
    private final GpsProperties properties;

    public DirectionObservationCalculator(
            HaversineDistanceCalculator distanceCalculator,
            BearingCalculator bearingCalculator,
            GpsProperties properties
    ) {
        this.distanceCalculator = distanceCalculator;
        this.bearingCalculator = bearingCalculator;
        this.properties = properties;
    }

    public DirectionObservation calculate(
            List<GpsLocation> snapshot,
            boolean[] validAdjacentSegments
    ) {
        if (validAdjacentSegments.length != Math.max(0, snapshot.size() - 1)) {
            throw new IllegalArgumentException("인접 구간 유효성 개수가 좌표와 맞지 않습니다.");
        }

        List<List<GpsLocation>> chains = validChains(
                snapshot,
                validAdjacentSegments
        );
        List<Double> samples = chains.stream()
                .flatMap(chain -> directionSamples(chain).stream())
                .toList();
        Double representativeBearing = chains.isEmpty()
                ? null
                : bearingToLatestPoint(chains.getLast());

        return new DirectionObservation(
                representativeBearing,
                List.copyOf(samples)
        );
    }

    private List<List<GpsLocation>> validChains(
            List<GpsLocation> snapshot,
            boolean[] validAdjacentSegments
    ) {
        List<List<GpsLocation>> chains = new ArrayList<>();
        List<GpsLocation> currentChain = new ArrayList<>();

        for (int edgeIndex = 0; edgeIndex < validAdjacentSegments.length; edgeIndex++) {
            if (validAdjacentSegments[edgeIndex]) {
                if (currentChain.isEmpty()) {
                    currentChain.add(snapshot.get(edgeIndex));
                }
                currentChain.add(snapshot.get(edgeIndex + 1));
            } else if (!currentChain.isEmpty()) {
                chains.add(List.copyOf(currentChain));
                currentChain.clear();
            }
        }
        if (!currentChain.isEmpty()) {
            chains.add(List.copyOf(currentChain));
        }
        return chains;
    }

    private List<Double> directionSamples(List<GpsLocation> chain) {
        List<Double> samples = new ArrayList<>();
        for (int endIndex = 1; endIndex < chain.size(); endIndex++) {
            GpsLocation end = chain.get(endIndex);
            for (int startIndex = endIndex - 1; startIndex >= 0; startIndex--) {
                GpsLocation start = chain.get(startIndex);
                if (hasMinimumDisplacement(start, end)) {
                    samples.add(bearingCalculator.bearingDegrees(start, end));
                    break;
                }
            }
        }
        return samples;
    }

    private Double bearingToLatestPoint(List<GpsLocation> chain) {
        GpsLocation end = chain.getLast();
        for (int startIndex = chain.size() - 2; startIndex >= 0; startIndex--) {
            GpsLocation start = chain.get(startIndex);
            if (hasMinimumDisplacement(start, end)) {
                return bearingCalculator.bearingDegrees(start, end);
            }
        }
        return null;
    }

    private boolean hasMinimumDisplacement(GpsLocation start, GpsLocation end) {
        return distanceCalculator.distanceMeters(start, end)
                >= properties.minBearingDisplacementMeters();
    }

    public record DirectionObservation(
            Double representativeBearingDegrees,
            List<Double> bearingSamplesDegrees
    ) {
    }
}
