package com.example.restplace.place.external;

import com.example.restplace.place.sync.PlaceUpsertCandidate;

import java.util.List;

public record PlaceDataBatch(
        List<PlaceUpsertCandidate> places,
        int requestedPageCount,
        int fetchedCount,
        int normalizedCount,
        int missingNameCount,
        int missingExternalIdCount,
        int missingCoordinateCount,
        int invalidLatitudeCount,
        int invalidLongitudeCount,
        int unknownCategoryCount,
        int unsupportedDirectionCount
) {

    public PlaceDataBatch {
        places = List.copyOf(places);
    }

    public int skippedCount() {
        return fetchedCount - normalizedCount;
    }
}
