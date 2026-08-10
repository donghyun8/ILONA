package com.example.restplace.place.sync;

import java.time.Instant;

public record PlaceSyncResult(
        String source,
        boolean dryRun,
        Instant startedAt,
        Instant finishedAt,
        boolean success,
        String failureReason,
        int requestedPageCount,
        int fetchedCount,
        int normalizedCount,
        int insertedCount,
        int updatedCount,
        int unchangedCount,
        int skippedCount,
        int missingNameCount,
        int missingExternalIdCount,
        int missingCoordinateCount,
        int invalidCoordinateCount,
        int unknownCategoryCount,
        int unsupportedDirectionCount,
        int duplicateCount,
        int failedCount
) {

    public int upsertedCount() {
        return insertedCount + updatedCount;
    }
}
