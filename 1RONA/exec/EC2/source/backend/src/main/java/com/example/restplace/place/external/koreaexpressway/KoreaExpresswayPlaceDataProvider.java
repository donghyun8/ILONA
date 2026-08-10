package com.example.restplace.place.external.koreaexpressway;

import com.example.restplace.place.external.PlaceDataBatch;
import com.example.restplace.place.external.PlaceDataProvider;
import com.example.restplace.place.external.koreaexpressway.dto.KoreaExpresswayRestAreaItem;
import com.example.restplace.place.external.koreaexpressway.dto.KoreaExpresswayRestAreaResponse;
import com.example.restplace.place.external.koreaexpressway.exception.KoreaExpresswayApiException;
import com.example.restplace.place.external.koreaexpressway.exception.KoreaExpresswayErrorType;
import com.example.restplace.place.sync.PlaceUpsertCandidate;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.stream.Collectors;

@Component
public class KoreaExpresswayPlaceDataProvider implements PlaceDataProvider {

    private static final Logger log = LoggerFactory.getLogger(
            KoreaExpresswayPlaceDataProvider.class
    );

    private final KoreaExpresswayApiClient apiClient;
    private final KoreaExpresswayPlaceNormalizer normalizer;
    private final KoreaExpresswayProperties properties;

    public KoreaExpresswayPlaceDataProvider(
            KoreaExpresswayApiClient apiClient,
            KoreaExpresswayPlaceNormalizer normalizer,
            KoreaExpresswayProperties properties
    ) {
        this.apiClient = apiClient;
        this.normalizer = normalizer;
        this.properties = properties;
    }

    @Override
    public String providerCode() {
        return KoreaExpresswayPlaceNormalizer.SOURCE;
    }

    @Override
    public PlaceDataBatch collect() {
        var accumulator = new CollectionAccumulator();
        Set<String> pageSignatures = new HashSet<>();

        for (int pageNumber = 1;
             pageNumber <= properties.maxPages();
             pageNumber++) {
            log.info(
                    "Korea Expressway page request started: page={}, "
                            + "pageSize={}",
                    pageNumber,
                    properties.pageSize()
            );
            KoreaExpresswayRestAreaResponse response = apiClient.fetchPage(
                    pageNumber,
                    properties.pageSize()
            );
            validatePage(response, pageNumber);
            accumulator.requestedPageCount++;

            List<KoreaExpresswayRestAreaItem> items = response.list();
            if (!items.isEmpty()
                    && !pageSignatures.add(pageSignature(items))) {
                throw new KoreaExpresswayApiException(
                        KoreaExpresswayErrorType.MALFORMED_RESPONSE,
                        pageNumber
                );
            }

            items.forEach(item -> collectItem(item, accumulator));
            log.info(
                    "Korea Expressway page collected: page={}, "
                            + "items={}, cumulative={}",
                    pageNumber,
                    items.size(),
                    accumulator.fetchedCount
            );

            if (isLastPage(response, accumulator.fetchedCount)) {
                return accumulator.toBatch();
            }
        }

        throw new KoreaExpresswayApiException(
                KoreaExpresswayErrorType.PAGINATION_LIMIT_EXCEEDED,
                properties.maxPages()
        );
    }

    private void validatePage(
            KoreaExpresswayRestAreaResponse response,
            int requestedPageNumber
    ) {
        if (response.pageNo() != null
                && response.pageNo() != requestedPageNumber) {
            throw new KoreaExpresswayApiException(
                    KoreaExpresswayErrorType.MALFORMED_RESPONSE,
                    requestedPageNumber
            );
        }
        if (response.numOfRows() != null && response.numOfRows() < 1) {
            throw new KoreaExpresswayApiException(
                    KoreaExpresswayErrorType.MALFORMED_RESPONSE,
                    requestedPageNumber
            );
        }
    }

    private void collectItem(
            KoreaExpresswayRestAreaItem item,
            CollectionAccumulator accumulator
    ) {
        accumulator.fetchedCount++;
        var result = normalizer.normalizeRestArea(item);
        if (result.unsupportedDirection()) {
            accumulator.unsupportedDirectionCount++;
        }
        if (result.accepted()) {
            accumulator.places.add(result.place());
            accumulator.normalizedCount++;
            return;
        }

        switch (result.skipReason()) {
            case MISSING_NAME -> accumulator.missingNameCount++;
            case MISSING_EXTERNAL_ID ->
                    accumulator.missingExternalIdCount++;
            case MISSING_COORDINATE ->
                    accumulator.missingCoordinateCount++;
            case INVALID_LATITUDE ->
                    accumulator.invalidLatitudeCount++;
            case INVALID_LONGITUDE ->
                    accumulator.invalidLongitudeCount++;
            case UNKNOWN_CATEGORY ->
                    accumulator.unknownCategoryCount++;
            case NONE -> throw new IllegalStateException(
                    "Rejected normalization result requires a skip reason."
            );
        }
    }

    private boolean isLastPage(
            KoreaExpresswayRestAreaResponse response,
            int fetchedCount
    ) {
        if (response.list().isEmpty()) {
            return true;
        }
        if (fetchedCount >= response.count()) {
            return true;
        }
        if (response.pageSize() != null && response.pageNo() != null) {
            return response.pageNo() >= response.pageSize();
        }
        return response.list().size() < properties.pageSize();
    }

    private String pageSignature(
            List<KoreaExpresswayRestAreaItem> items
    ) {
        return items.stream()
                .map(item -> String.join(
                        "\u001f",
                        value(item.serviceAreaCode()),
                        value(item.stdRestCd()),
                        value(item.unitCode()),
                        value(item.unitName()),
                        value(item.xValue()),
                        value(item.yValue())
                ))
                .collect(Collectors.joining("\u001e"));
    }

    private String value(String value) {
        return value == null ? "" : value;
    }

    private static class CollectionAccumulator {

        private final List<PlaceUpsertCandidate> places = new ArrayList<>();
        private int requestedPageCount;
        private int fetchedCount;
        private int normalizedCount;
        private int missingNameCount;
        private int missingExternalIdCount;
        private int missingCoordinateCount;
        private int invalidLatitudeCount;
        private int invalidLongitudeCount;
        private int unknownCategoryCount;
        private int unsupportedDirectionCount;

        private PlaceDataBatch toBatch() {
            return new PlaceDataBatch(
                    places,
                    requestedPageCount,
                    fetchedCount,
                    normalizedCount,
                    missingNameCount,
                    missingExternalIdCount,
                    missingCoordinateCount,
                    invalidLatitudeCount,
                    invalidLongitudeCount,
                    unknownCategoryCount,
                    unsupportedDirectionCount
            );
        }
    }
}
