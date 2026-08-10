package com.example.restplace.place.external.koreaexpressway;

import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.place.external.koreaexpressway.dto.KoreaExpresswayRestAreaItem;
import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class KoreaExpresswayPlaceNormalizerTest {

    private final KoreaExpresswayPlaceNormalizer normalizer =
            new KoreaExpresswayPlaceNormalizer();

    @Test
    void normalizesOfficialRestAreaItemWithoutInventingDirection() {
        var result = normalizer.normalizeRestArea(item(
                "  서울만남(부산)휴게소  ",
                " A00001 ",
                "37.459939",
                "127.042514"
        ));

        assertThat(result.accepted()).isTrue();
        assertThat(result.place().source())
                .isEqualTo(KoreaExpresswayPlaceNormalizer.SOURCE);
        assertThat(result.place().externalPlaceId()).isEqualTo("A00001");
        assertThat(result.place().name())
                .isEqualTo("서울만남(부산)휴게소");
        assertThat(result.place().category())
                .isEqualTo(PlaceCategory.REST_AREA);
        assertThat(result.place().latitude()).isEqualTo(37.459939);
        assertThat(result.place().longitude()).isEqualTo(127.042514);
        assertThat(result.place().highwayDirection())
                .isEqualTo("UNKNOWN");
        assertThat(result.place().roadSideHint()).isEqualTo("UNKNOWN");
        assertThat(result.unsupportedDirection()).isFalse();
    }

    @Test
    void restAreaEndpointDeterminesCategoryWithoutNameInference() {
        var result = normalizer.normalizeRestArea(item(
                "시설 유형 표기가 없는 공식 장소",
                "A00002",
                "37.0",
                "127.0"
        ));

        assertThat(result.accepted()).isTrue();
        assertThat(result.place().category())
                .isEqualTo(PlaceCategory.REST_AREA);
    }

    @Test
    void restAreaEndpointDoesNotInferDirectionFromName() {
        var result = normalizer.normalizeRestArea(item(
                "서울만남(부산)휴게소",
                "A00001",
                "37.0",
                "127.0"
        ));

        assertThat(result.place().highwayDirection())
                .isEqualTo("UNKNOWN");
        assertThat(result.place().roadSideHint()).isEqualTo("UNKNOWN");
        assertThat(result.unsupportedDirection()).isFalse();
    }

    @Test
    void rejectsMissingRequiredFields() {
        assertThat(normalizer.normalizeRestArea(item(
                " ",
                "A00001",
                "37.0",
                "127.0"
        )).skipReason()).isEqualTo(
                KoreaExpresswayPlaceNormalizer.SkipReason.MISSING_NAME
        );
        assertThat(normalizer.normalizeRestArea(item(
                "휴게소",
                null,
                "37.0",
                "127.0"
        )).skipReason()).isEqualTo(
                KoreaExpresswayPlaceNormalizer.SkipReason
                        .MISSING_EXTERNAL_ID
        );
    }

    @Test
    void rejectsMissingInvalidAndZeroCoordinates() {
        assertThat(normalizer.normalizeRestArea(item(
                "휴게소",
                "A1",
                null,
                "127.0"
        )).skipReason()).isEqualTo(
                KoreaExpresswayPlaceNormalizer.SkipReason.MISSING_COORDINATE
        );
        assertThat(normalizer.normalizeRestArea(item(
                "휴게소",
                "A1",
                "91",
                "127.0"
        )).skipReason()).isEqualTo(
                KoreaExpresswayPlaceNormalizer.SkipReason.INVALID_LATITUDE
        );
        assertThat(normalizer.normalizeRestArea(item(
                "휴게소",
                "A1",
                "37.0",
                "181"
        )).skipReason()).isEqualTo(
                KoreaExpresswayPlaceNormalizer.SkipReason.INVALID_LONGITUDE
        );
        assertThat(normalizer.normalizeRestArea(item(
                "휴게소",
                "A1",
                "0",
                "0"
        )).skipReason()).isEqualTo(
                KoreaExpresswayPlaceNormalizer.SkipReason.MISSING_COORDINATE
        );
    }

    @Test
    void rejectsNonFiniteCoordinates() {
        assertThat(normalizer.normalizeRestArea(item(
                "휴게소",
                "A1",
                "NaN",
                "127"
        )).skipReason()).isEqualTo(
                KoreaExpresswayPlaceNormalizer.SkipReason.INVALID_LATITUDE
        );
        assertThat(normalizer.normalizeRestArea(item(
                "휴게소",
                "A1",
                "37",
                "Infinity"
        )).skipReason()).isEqualTo(
                KoreaExpresswayPlaceNormalizer.SkipReason.INVALID_LONGITUDE
        );
    }

    private KoreaExpresswayRestAreaItem item(
            String name,
            String externalId,
            String latitude,
            String longitude
    ) {
        return new KoreaExpresswayRestAreaItem(
                name,
                "001",
                "경부선",
                "0010",
                longitude,
                latitude,
                "000001",
                externalId
        );
    }
}
