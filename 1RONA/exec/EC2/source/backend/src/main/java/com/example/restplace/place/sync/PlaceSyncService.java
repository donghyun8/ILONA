package com.example.restplace.place.sync;

import com.example.restplace.place.external.PlaceDataBatch;
import com.example.restplace.place.external.PlaceDataProvider;
import com.example.restplace.place.external.PlaceDataProviderRegistry;
import com.example.restplace.place.external.koreaexpressway.KoreaExpresswayProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

@Service
public class PlaceSyncService {

    private static final Logger log = LoggerFactory.getLogger(
            PlaceSyncService.class
    );

    private final PlaceDataProviderRegistry providerRegistry;
    private final PlaceBatchUpsertWriter writer;
    private final KoreaExpresswayProperties properties;

    public PlaceSyncService(
            PlaceDataProviderRegistry providerRegistry,
            PlaceBatchUpsertWriter writer,
            KoreaExpresswayProperties properties
    ) {
        this.providerRegistry = providerRegistry;
        this.writer = writer;
        this.properties = properties;
    }

    public PlaceSyncResult sync(String providerCode, boolean dryRun) {
        PlaceDataProvider provider = providerRegistry.getRequired(
                providerCode
        );
        Instant startedAt = Instant.now();
        log.info(
                "Place synchronization started: provider={}, dryRun={}",
                provider.providerCode(),
                dryRun
        );
        PlaceDataBatch batch = provider.collect();
        log.info(
                "Place collection normalized: provider={}, pages={}, "
                        + "fetched={}, normalized={}, skipped={}",
                provider.providerCode(),
                batch.requestedPageCount(),
                batch.fetchedCount(),
                batch.normalizedCount(),
                batch.skippedCount()
        );
        Map<String, PlaceUpsertCandidate> unique = new LinkedHashMap<>();
        int duplicateCount = 0;
        for (PlaceUpsertCandidate place : batch.places()) {
            if (unique.putIfAbsent(place.externalPlaceId(), place) != null) {
                duplicateCount++;
            }
        }

        if (dryRun) {
            PlaceSyncResult result = result(
                    batch,
                    true,
                    0,
                    0,
                    0,
                    duplicateCount,
                    0,
                    startedAt,
                    null,
                    provider.providerCode()
            );
            logCompletion(result);
            return result;
        }

        List<PlaceUpsertCandidate> places = new ArrayList<>(
                unique.values()
        );
        int insertedCount = 0;
        int updatedCount = 0;
        int unchangedCount = 0;
        int completedCount = 0;

        for (int start = 0;
             start < places.size();
             start += properties.batchSize()) {
            int end = Math.min(
                    start + properties.batchSize(),
                    places.size()
            );
            List<PlaceUpsertCandidate> chunk = List.copyOf(
                    places.subList(start, end)
            );
            try {
                log.info(
                        "Place upsert chunk started: provider={}, "
                                + "from={}, size={}",
                        provider.providerCode(),
                        start,
                        chunk.size()
                );
                List<PlaceUpsertOutcome> outcomes =
                        writer.writeChunk(chunk);
                insertedCount += Math.toIntExact(
                        outcomes.stream()
                                .filter(PlaceUpsertOutcome::inserted)
                                .count()
                );
                updatedCount += Math.toIntExact(
                        outcomes.stream()
                                .filter(outcome -> !outcome.inserted())
                                .count()
                );
                unchangedCount += chunk.size() - outcomes.size();
                completedCount += chunk.size();
                log.info(
                        "Place upsert chunk completed: provider={}, "
                                + "completed={}, total={}",
                        provider.providerCode(),
                        completedCount,
                        places.size()
                );
            } catch (RuntimeException exception) {
                PlaceSyncResult partial = result(
                        batch,
                        false,
                        insertedCount,
                        updatedCount,
                        unchangedCount,
                        duplicateCount,
                        places.size() - completedCount,
                        startedAt,
                        "DATABASE_UPSERT_FAILED",
                        provider.providerCode()
                );
                log.warn(
                        "Place synchronization failed: provider={}, "
                                + "stage=database-upsert, completed={}, "
                                + "failed={}",
                        provider.providerCode(),
                        completedCount,
                        partial.failedCount()
                );
                throw new PlaceSyncException(partial, exception);
            }
        }

        PlaceSyncResult result = result(
                batch,
                false,
                insertedCount,
                updatedCount,
                unchangedCount,
                duplicateCount,
                0,
                startedAt,
                null,
                provider.providerCode()
        );
        logCompletion(result);
        return result;
    }

    private PlaceSyncResult result(
            PlaceDataBatch batch,
            boolean dryRun,
            int insertedCount,
            int updatedCount,
            int unchangedCount,
            int duplicateCount,
            int failedCount,
            Instant startedAt,
            String failureReason,
            String providerCode
    ) {
        Instant finishedAt = Instant.now();
        return new PlaceSyncResult(
                providerCode,
                dryRun,
                startedAt,
                finishedAt,
                failedCount == 0,
                failureReason,
                batch.requestedPageCount(),
                batch.fetchedCount(),
                batch.normalizedCount(),
                insertedCount,
                updatedCount,
                unchangedCount,
                batch.skippedCount(),
                batch.missingNameCount(),
                batch.missingExternalIdCount(),
                batch.missingCoordinateCount(),
                batch.invalidLatitudeCount()
                        + batch.invalidLongitudeCount(),
                batch.unknownCategoryCount(),
                batch.unsupportedDirectionCount(),
                duplicateCount,
                failedCount
        );
    }

    private void logCompletion(PlaceSyncResult result) {
        log.info(
                "Place synchronization finished: provider={}, "
                        + "success={}, dryRun={}, upserted={}, "
                        + "unchanged={}, skipped={}, durationMs={}",
                result.source(),
                result.success(),
                result.dryRun(),
                result.upsertedCount(),
                result.unchangedCount(),
                result.skippedCount(),
                Duration.between(
                        result.startedAt(),
                        result.finishedAt()
                ).toMillis()
        );
    }
}
