package com.example.restplace.recommendation.candidate.policy;

import com.example.restplace.gps.calculator.BearingCalculator;
import com.example.restplace.gps.domain.CurrentDrivingContext;
import com.example.restplace.gps.domain.DrivingStateStatus;
import com.example.restplace.place.query.NearbyPlace;
import com.example.restplace.recommendation.candidate.config.CandidateSelectionProperties;
import com.example.restplace.recommendation.candidate.domain.DirectionBand;
import org.springframework.stereotype.Component;

import java.util.Objects;

@Component
public class DirectionPolicy {

    private static final double FULL_CIRCLE_DEGREES = 360.0;
    private static final double HALF_CIRCLE_DEGREES = 180.0;
    private static final double FORWARD_MAX_DEGREES = 60.0;
    private static final double SIDE_MAX_DEGREES = 120.0;

    private final BearingCalculator bearingCalculator;
    private final CandidateSelectionProperties properties;

    public DirectionPolicy(
            BearingCalculator bearingCalculator,
            CandidateSelectionProperties properties
    ) {
        this.bearingCalculator = bearingCalculator;
        this.properties = properties;
    }

    public DirectionAssessment assess(
            CurrentDrivingContext context,
            NearbyPlace place
    ) {
        Objects.requireNonNull(context, "context must not be null.");
        Objects.requireNonNull(place, "place must not be null.");

        if (!isDirectionApplicable(context)
                || place.distanceMeters()
                <= properties.minBearingDistanceMeters()) {
            return DirectionAssessment.notApplied(context.confidence());
        }

        double bearingToPlace = bearingCalculator.bearingDegrees(
                context.latitude().doubleValue(),
                context.longitude().doubleValue(),
                place.latitude(),
                place.longitude()
        );
        double angleDifference = minimumAngleDifference(
                context.bearingDegrees(),
                bearingToPlace
        );
        double confidenceFactor = Math.clamp(
                context.confidence(),
                0.0,
                1.0
        );
        double contribution = confidenceFactor == 0.0
                ? 0.0
                : properties.directionWeight()
                * rawDirectionSignal(angleDifference)
                * confidenceFactor;

        return new DirectionAssessment(
                bearingToPlace,
                angleDifference,
                classify(angleDifference),
                context.confidence(),
                true,
                contribution
        );
    }

    public boolean isDirectionApplicable(CurrentDrivingContext context) {
        Objects.requireNonNull(context, "context must not be null.");
        return context.hasLocation()
                && context.state() == DrivingStateStatus.READY
                && Boolean.FALSE.equals(context.stationary())
                && context.bearingDegrees() != null
                && context.confidence() != null;
    }

    public double minimumAngleDifference(
            double headingDegrees,
            double placeBearingDegrees
    ) {
        double heading = normalizeBearing(headingDegrees);
        double placeBearing = normalizeBearing(placeBearingDegrees);
        double rawDifference = Math.abs(heading - placeBearing);
        return Math.min(
                rawDifference,
                FULL_CIRCLE_DEGREES - rawDifference
        );
    }

    public DirectionBand classify(Double angleDifferenceDegrees) {
        if (angleDifferenceDegrees == null) {
            return DirectionBand.UNKNOWN;
        }
        requireFinite(angleDifferenceDegrees, "angleDifferenceDegrees");
        if (angleDifferenceDegrees < 0.0
                || angleDifferenceDegrees > HALF_CIRCLE_DEGREES) {
            throw new IllegalArgumentException(
                    "angleDifferenceDegrees must be between 0 and 180."
            );
        }
        if (angleDifferenceDegrees <= FORWARD_MAX_DEGREES) {
            return DirectionBand.FORWARD;
        }
        if (angleDifferenceDegrees <= SIDE_MAX_DEGREES) {
            return DirectionBand.SIDE;
        }
        return DirectionBand.REAR;
    }

    public double rawDirectionSignal(double angleDifferenceDegrees) {
        classify(angleDifferenceDegrees);
        return Math.cos(Math.toRadians(angleDifferenceDegrees));
    }

    private double normalizeBearing(double bearingDegrees) {
        requireFinite(bearingDegrees, "bearingDegrees");
        double normalized = bearingDegrees % FULL_CIRCLE_DEGREES;
        return normalized < 0.0
                ? normalized + FULL_CIRCLE_DEGREES
                : normalized;
    }

    private void requireFinite(double value, String fieldName) {
        if (!Double.isFinite(value)) {
            throw new IllegalArgumentException(fieldName + " must be finite.");
        }
    }

    public record DirectionAssessment(
            Double bearingToPlaceDegrees,
            Double angleDifferenceDegrees,
            DirectionBand directionBand,
            Double gpsConfidence,
            boolean directionApplied,
            double directionContribution
    ) {

        public static DirectionAssessment notApplied(Double gpsConfidence) {
            return new DirectionAssessment(
                    null,
                    null,
                    DirectionBand.UNKNOWN,
                    gpsConfidence,
                    false,
                    0.0
            );
        }
    }
}
