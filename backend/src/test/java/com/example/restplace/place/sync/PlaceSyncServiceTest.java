package com.example.restplace.place.sync;

import com.example.restplace.place.domain.PlaceCategory;
import com.example.restplace.place.external.PlaceDataBatch;
import com.example.restplace.place.external.PlaceDataProvider;
import com.example.restplace.place.external.PlaceDataProviderRegistry;
import com.example.restplace.place.external.koreaexpressway.KoreaExpresswayProperties;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.net.URI;
import java.time.Duration;
import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class PlaceSyncServiceTest {

    private final PlaceDataProvider provider = mock(PlaceDataProvider.class);
    private final PlaceBatchUpsertWriter writer = mock(
            PlaceBatchUpsertWriter.class
    );

    @Test
    void dryRunCollectsAndDeduplicatesWithoutDatabaseWrites() {
        when(provider.providerCode()).thenReturn("KOREA_EXPRESSWAY");
        when(provider.collect()).thenReturn(batch(List.of(
                place("A1", "휴게소 A"),
                place("A1", "중복 휴게소 A"),
                place("A2", "휴게소 B")
        )));

        PlaceSyncResult result = service(2).sync(
                "KOREA_EXPRESSWAY",
                true
        );

        assertThat(result.dryRun()).isTrue();
        assertThat(result.fetchedCount()).isEqualTo(3);
        assertThat(result.normalizedCount()).isEqualTo(3);
        assertThat(result.duplicateCount()).isEqualTo(1);
        assertThat(result.upsertedCount()).isZero();
        assertThat(result.success()).isTrue();
        assertThat(result.failureReason()).isNull();
        assertThat(result.finishedAt()).isAfterOrEqualTo(result.startedAt());
        verify(writer, never()).writeChunk(
                org.mockito.ArgumentMatchers.anyList()
        );
    }

    @Test
    void writesChunksAndSeparatesInsertUpdateAndUnchangedCounts() {
        when(provider.providerCode()).thenReturn("KOREA_EXPRESSWAY");
        when(provider.collect()).thenReturn(batch(List.of(
                place("A1", "휴게소 A"),
                place("A2", "휴게소 B"),
                place("A3", "휴게소 C")
        )));
        when(writer.writeChunk(org.mockito.ArgumentMatchers.anyList()))
                .thenReturn(List.of(
                        new PlaceUpsertOutcome("A1", true),
                        new PlaceUpsertOutcome("A2", false)
                ))
                .thenReturn(List.of());

        PlaceSyncResult result = service(2).sync(
                "KOREA_EXPRESSWAY",
                false
        );

        assertThat(result.insertedCount()).isEqualTo(1);
        assertThat(result.updatedCount()).isEqualTo(1);
        assertThat(result.unchangedCount()).isEqualTo(1);
        assertThat(result.failedCount()).isZero();

        @SuppressWarnings("unchecked")
        ArgumentCaptor<List<PlaceUpsertCandidate>> captor =
                ArgumentCaptor.forClass(List.class);
        verify(writer, times(2)).writeChunk(captor.capture());
        assertThat(captor.getAllValues())
                .extracting(List::size)
                .containsExactly(2, 1);
    }

    @Test
    void reportsPartialCountsWhenAChunkFails() {
        when(provider.providerCode()).thenReturn("KOREA_EXPRESSWAY");
        when(provider.collect()).thenReturn(batch(List.of(
                place("A1", "휴게소 A"),
                place("A2", "휴게소 B"),
                place("A3", "휴게소 C")
        )));
        when(writer.writeChunk(org.mockito.ArgumentMatchers.anyList()))
                .thenReturn(List.of(
                        new PlaceUpsertOutcome("A1", true),
                        new PlaceUpsertOutcome("A2", true)
                ))
                .thenThrow(new IllegalStateException("DB unavailable"));

        assertThatThrownBy(() -> service(2).sync(
                "KOREA_EXPRESSWAY",
                false
        ))
                .isInstanceOfSatisfying(
                        PlaceSyncException.class,
                        exception -> {
                            assertThat(exception.partialResult()
                                    .insertedCount()).isEqualTo(2);
                            assertThat(exception.partialResult()
                                    .failedCount()).isEqualTo(1);
                            assertThat(exception.partialResult().success())
                                    .isFalse();
                            assertThat(exception.partialResult()
                                    .failureReason())
                                    .isEqualTo("DATABASE_UPSERT_FAILED");
                        }
                );
    }

    private PlaceSyncService service(int batchSize) {
        return new PlaceSyncService(
                new PlaceDataProviderRegistry(List.of(provider)),
                writer,
                properties(batchSize)
        );
    }

    private PlaceDataBatch batch(List<PlaceUpsertCandidate> places) {
        return new PlaceDataBatch(
                places,
                1,
                places.size(),
                places.size(),
                0,
                0,
                0,
                0,
                0,
                0,
                0
        );
    }

    private PlaceUpsertCandidate place(String id, String name) {
        return new PlaceUpsertCandidate(
                "KOREA_EXPRESSWAY",
                id,
                name,
                PlaceCategory.REST_AREA,
                37.0,
                127.0,
                "0010",
                "UNKNOWN",
                "UNKNOWN",
                false,
                false,
                false
        );
    }

    private KoreaExpresswayProperties properties(int batchSize) {
        return new KoreaExpresswayProperties(
                URI.create("https://mock.ex"),
                "test-key",
                Duration.ofSeconds(1),
                Duration.ofSeconds(1),
                100,
                100,
                0,
                Duration.ZERO,
                batchSize,
                false
        );
    }
}
