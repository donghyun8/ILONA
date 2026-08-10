package com.example.restplace.place.external.koreaexpressway;

import com.example.restplace.place.external.koreaexpressway.dto.KoreaExpresswayRestAreaItem;
import com.example.restplace.place.external.koreaexpressway.dto.KoreaExpresswayRestAreaResponse;
import com.example.restplace.place.external.koreaexpressway.exception.KoreaExpresswayApiException;
import com.example.restplace.place.external.koreaexpressway.exception.KoreaExpresswayErrorType;
import org.junit.jupiter.api.Test;

import java.net.URI;
import java.time.Duration;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class KoreaExpresswayPlaceDataProviderTest {

    private final KoreaExpresswayApiClient client = mock(
            KoreaExpresswayApiClient.class
    );
    private final KoreaExpresswayPlaceNormalizer normalizer =
            new KoreaExpresswayPlaceNormalizer();

    @Test
    void collectsSinglePage() {
        var provider = provider(2, 3);
        when(client.fetchPage(1, 2)).thenReturn(
                page(1, 2, 1, item("A1"))
        );

        var batch = provider.collect();

        assertThat(batch.requestedPageCount()).isEqualTo(1);
        assertThat(batch.fetchedCount()).isEqualTo(1);
        assertThat(batch.normalizedCount()).isEqualTo(1);
        assertThat(batch.places()).hasSize(1);
        verify(client).fetchPage(1, 2);
    }

    @Test
    void collectsMultiplePagesUntilTotalCount() {
        var provider = provider(2, 3);
        when(client.fetchPage(1, 2)).thenReturn(
                page(1, 2, 3, item("A1"), item("A2"))
        );
        when(client.fetchPage(2, 2)).thenReturn(
                page(2, 2, 3, item("A3"))
        );

        var batch = provider.collect();

        assertThat(batch.requestedPageCount()).isEqualTo(2);
        assertThat(batch.places())
                .extracting(place -> place.externalPlaceId())
                .containsExactly("A1", "A2", "A3");
    }

    @Test
    void stopsOnEmptyPageWhenTotalCountIsInconsistent() {
        var provider = provider(2, 3);
        when(client.fetchPage(1, 2)).thenReturn(
                page(1, 2, 10, item("A1"), item("A2"))
        );
        when(client.fetchPage(2, 2)).thenReturn(
                page(2, 2, 10)
        );

        var batch = provider.collect();

        assertThat(batch.requestedPageCount()).isEqualTo(2);
        assertThat(batch.fetchedCount()).isEqualTo(2);
    }

    @Test
    void stopsOnShortPageEvenWhenTotalCountIsTooLarge() {
        var provider = provider(3, 3);
        when(client.fetchPage(1, 3)).thenReturn(
                new KoreaExpresswayRestAreaResponse(
                        100,
                        List.of(item("A1"), item("A2")),
                        1,
                        3,
                        null,
                        "인증키가 유효합니다.",
                        "SUCCESS"
                )
        );

        var batch = provider.collect();

        assertThat(batch.requestedPageCount()).isEqualTo(1);
        assertThat(batch.fetchedCount()).isEqualTo(2);
    }

    @Test
    void trustsOfficialTotalPagesWhenPageIsShorterThanRequestedSize() {
        var provider = provider(3, 3);
        when(client.fetchPage(1, 3)).thenReturn(
                new KoreaExpresswayRestAreaResponse(
                        4,
                        List.of(item("A1"), item("A2")),
                        1,
                        3,
                        2,
                        "인증키가 유효합니다.",
                        "SUCCESS"
                )
        );
        when(client.fetchPage(2, 3)).thenReturn(
                new KoreaExpresswayRestAreaResponse(
                        4,
                        List.of(item("A3"), item("A4")),
                        2,
                        3,
                        2,
                        "인증키가 유효합니다.",
                        "SUCCESS"
                )
        );

        var batch = provider.collect();

        assertThat(batch.requestedPageCount()).isEqualTo(2);
        assertThat(batch.fetchedCount()).isEqualTo(4);
    }

    @Test
    void rejectsRepeatedPageContent() {
        var provider = provider(2, 3);
        KoreaExpresswayRestAreaItem first = item("A1");
        KoreaExpresswayRestAreaItem second = item("A2");
        when(client.fetchPage(1, 2)).thenReturn(
                page(1, 2, 100, first, second)
        );
        when(client.fetchPage(2, 2)).thenReturn(
                page(2, 2, 100, first, second)
        );

        assertThatThrownBy(provider::collect)
                .isInstanceOfSatisfying(
                        KoreaExpresswayApiException.class,
                        exception -> assertThat(exception.errorType())
                                .isEqualTo(
                                        KoreaExpresswayErrorType
                                                .MALFORMED_RESPONSE
                                )
                );
    }

    @Test
    void rejectsUnexpectedResponsePageNumber() {
        var provider = provider(2, 3);
        when(client.fetchPage(1, 2)).thenReturn(
                page(2, 2, 1, item("A1"))
        );

        assertThatThrownBy(provider::collect)
                .isInstanceOfSatisfying(
                        KoreaExpresswayApiException.class,
                        exception -> assertThat(exception.errorType())
                                .isEqualTo(
                                        KoreaExpresswayErrorType
                                                .MALFORMED_RESPONSE
                                )
                );
    }

    @Test
    void enforcesMaximumPageLimit() {
        var provider = provider(1, 2);
        when(client.fetchPage(1, 1)).thenReturn(
                page(1, 1, 100, item("A1"))
        );
        when(client.fetchPage(2, 1)).thenReturn(
                page(2, 1, 100, item("A2"))
        );

        assertThatThrownBy(provider::collect)
                .isInstanceOfSatisfying(
                        KoreaExpresswayApiException.class,
                        exception -> assertThat(exception.errorType())
                                .isEqualTo(
                                        KoreaExpresswayErrorType
                                                .PAGINATION_LIMIT_EXCEEDED
                                )
                );
    }

    @Test
    void countsInvalidRecordsWithoutFailingWholeCollection() {
        var provider = provider(10, 3);
        var missingName = new KoreaExpresswayRestAreaItem(
                null,
                "001",
                "경부선",
                "0010",
                "127",
                "37",
                "000001",
                "A1"
        );
        var invalidLatitude = new KoreaExpresswayRestAreaItem(
                "테스트 휴게소",
                "002",
                "경부선",
                "0010",
                "127",
                "91",
                "000002",
                "A2"
        );
        when(client.fetchPage(1, 10)).thenReturn(
                page(
                        1,
                        10,
                        3,
                        item("A3"),
                        missingName,
                        invalidLatitude
                )
        );

        var batch = provider.collect();

        assertThat(batch.fetchedCount()).isEqualTo(3);
        assertThat(batch.normalizedCount()).isEqualTo(1);
        assertThat(batch.skippedCount()).isEqualTo(2);
        assertThat(batch.missingNameCount()).isEqualTo(1);
        assertThat(batch.invalidLatitudeCount()).isEqualTo(1);
    }

    private KoreaExpresswayPlaceDataProvider provider(
            int pageSize,
            int maxPages
    ) {
        return new KoreaExpresswayPlaceDataProvider(
                client,
                normalizer,
                properties(pageSize, maxPages)
        );
    }

    private KoreaExpresswayProperties properties(
            int pageSize,
            int maxPages
    ) {
        return new KoreaExpresswayProperties(
                URI.create("https://mock.ex"),
                "test-key",
                Duration.ofSeconds(1),
                Duration.ofSeconds(1),
                pageSize,
                maxPages,
                0,
                Duration.ZERO,
                2,
                false
        );
    }

    private KoreaExpresswayRestAreaResponse page(
            int pageNumber,
            int numberOfRows,
            int totalCount,
            KoreaExpresswayRestAreaItem... items
    ) {
        int totalPages = totalCount == 0
                ? 0
                : (int) Math.ceil((double) totalCount / numberOfRows);
        return new KoreaExpresswayRestAreaResponse(
                totalCount,
                List.of(items),
                pageNumber,
                numberOfRows,
                totalPages,
                "인증키가 유효합니다.",
                "SUCCESS"
        );
    }

    private KoreaExpresswayRestAreaItem item(String externalId) {
        return new KoreaExpresswayRestAreaItem(
                "테스트 휴게소 " + externalId,
                externalId,
                "경부선",
                "0010",
                "127.0",
                "37.0",
                "STD-" + externalId,
                externalId
        );
    }
}
