package com.example.restplace.place.external.koreaexpressway;

import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.place.external.koreaexpressway.dto.KoreaExpresswayRestAreaItem;
import com.example.restplace.place.sync.PlaceUpsertCandidate;
import org.springframework.stereotype.Component;

@Component
public class KoreaExpresswayPlaceNormalizer {

    public static final String SOURCE = "KOREA_EXPRESSWAY";

    public NormalizationResult normalizeRestArea(
            KoreaExpresswayRestAreaItem item
    ) {
        String name = normalizeText(item.unitName());
        if (name == null) {
            return NormalizationResult.skipped(SkipReason.MISSING_NAME);
        }

        String externalId = normalizeText(item.serviceAreaCode());
        if (externalId == null) {
            return NormalizationResult.skipped(
                    SkipReason.MISSING_EXTERNAL_ID
            );
        }

        CoordinateResult coordinate = normalizeCoordinate(
                item.yValue(),
                item.xValue()
        );
        if (!coordinate.valid()) {
            return NormalizationResult.skipped(coordinate.skipReason());
        }

        return NormalizationResult.accepted(
                new PlaceUpsertCandidate(
                        SOURCE,
                        externalId,
                        name,
                        PlaceCategory.REST_AREA,
                        coordinate.latitude(),
                        coordinate.longitude(),
                        normalizeText(item.routeNo()),
                        "UNKNOWN",
                        "UNKNOWN",
                        false,
                        false,
                        false
                ),
                false
        );
    }

    private CoordinateResult normalizeCoordinate(
            String rawLatitude,
            String rawLongitude
    ) {
        String latitudeText = normalizeText(rawLatitude);
        String longitudeText = normalizeText(rawLongitude);
        if (latitudeText == null || longitudeText == null) {
            return CoordinateResult.skipped(SkipReason.MISSING_COORDINATE);
        }

        double latitude;
        try {
            latitude = Double.parseDouble(latitudeText);
        } catch (NumberFormatException exception) {
            return CoordinateResult.skipped(SkipReason.INVALID_LATITUDE);
        }
        double longitude;
        try {
            longitude = Double.parseDouble(longitudeText);
        } catch (NumberFormatException exception) {
            return CoordinateResult.skipped(SkipReason.INVALID_LONGITUDE);
        }

        if (!Double.isFinite(latitude)
                || latitude < -90.0
                || latitude > 90.0) {
            return CoordinateResult.skipped(SkipReason.INVALID_LATITUDE);
        }
        if (!Double.isFinite(longitude)
                || longitude < -180.0
                || longitude > 180.0) {
            return CoordinateResult.skipped(SkipReason.INVALID_LONGITUDE);
        }
        if (latitude == 0.0 && longitude == 0.0) {
            return CoordinateResult.skipped(SkipReason.MISSING_COORDINATE);
        }
        return CoordinateResult.accepted(latitude, longitude);
    }

    private String normalizeText(String value) {
        if (value == null) {
            return null;
        }
        String normalized = value.trim().replaceAll("\\s+", " ");
        return normalized.isEmpty() ? null : normalized;
    }

    public enum SkipReason {
        NONE,
        MISSING_NAME,
        MISSING_EXTERNAL_ID,
        MISSING_COORDINATE,
        INVALID_LATITUDE,
        INVALID_LONGITUDE,
        UNKNOWN_CATEGORY
    }

    public record NormalizationResult(
            PlaceUpsertCandidate place,
            SkipReason skipReason,
            boolean unsupportedDirection
    ) {

        static NormalizationResult accepted(
                PlaceUpsertCandidate place,
                boolean unsupportedDirection
        ) {
            return new NormalizationResult(
                    place,
                    SkipReason.NONE,
                    unsupportedDirection
            );
        }

        static NormalizationResult skipped(SkipReason skipReason) {
            return new NormalizationResult(null, skipReason, false);
        }

        public boolean accepted() {
            return place != null;
        }
    }

    private record CoordinateResult(
            double latitude,
            double longitude,
            SkipReason skipReason
    ) {

        static CoordinateResult accepted(
                double latitude,
                double longitude
        ) {
            return new CoordinateResult(
                    latitude,
                    longitude,
                    SkipReason.NONE
            );
        }

        static CoordinateResult skipped(SkipReason skipReason) {
            return new CoordinateResult(0.0, 0.0, skipReason);
        }

        boolean valid() {
            return skipReason == SkipReason.NONE;
        }
    }
}
