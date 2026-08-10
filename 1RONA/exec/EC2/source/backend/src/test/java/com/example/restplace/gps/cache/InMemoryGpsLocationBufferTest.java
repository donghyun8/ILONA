package com.example.restplace.gps.cache;

import com.example.restplace.gps.config.GpsProperties;
import com.example.restplace.gps.domain.GpsLocation;
import com.example.restplace.gps.support.GpsPropertiesTestFixture;
import org.junit.jupiter.api.Test;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.Clock;
import java.time.Duration;
import java.time.ZoneOffset;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.stream.IntStream;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class InMemoryGpsLocationBufferTest {

    private static final Instant NOW = Instant.parse("2026-07-29T13:00:10Z");

    @Test
    void storesOneLocation() {
        InMemoryGpsLocationBuffer buffer = bufferWithSize(3);
        GpsLocation location = location(1);

        int size = buffer.add(location);

        assertThat(size).isEqualTo(1);
        assertThat(buffer.snapshot()).containsExactly(location);
    }

    @Test
    void storesLocationsInInputOrder() {
        InMemoryGpsLocationBuffer buffer = bufferWithSize(3);
        GpsLocation first = location(1);
        GpsLocation second = location(2);
        GpsLocation third = location(3);

        buffer.add(first);
        buffer.add(second);
        buffer.add(third);

        assertThat(buffer.snapshot()).containsExactly(first, second, third);
    }

    @Test
    void removesOldestLocationWhenCapacityIsExceeded() {
        InMemoryGpsLocationBuffer buffer = bufferWithSize(2);
        GpsLocation first = location(1);
        GpsLocation second = location(2);
        GpsLocation third = location(3);

        buffer.add(first);
        buffer.add(second);
        int size = buffer.add(third);

        assertThat(size).isEqualTo(2);
        assertThat(buffer.snapshot()).containsExactly(second, third);
    }

    @Test
    void snapshotCannotMutateInternalState() {
        InMemoryGpsLocationBuffer buffer = bufferWithSize(2);
        GpsLocation location = location(1);
        buffer.add(location);

        List<GpsLocation> snapshot = buffer.snapshot();

        assertThatThrownBy(() -> snapshot.clear())
                .isInstanceOf(UnsupportedOperationException.class);
        assertThat(buffer.snapshot()).containsExactly(location);
    }

    @Test
    void removesLocationsOlderThanMaxAge() {
        InMemoryGpsLocationBuffer buffer = bufferWithSize(3);
        buffer.add(new GpsLocation(
                new BigDecimal("37.123456"),
                new BigDecimal("127.123456"),
                NOW.minusSeconds(16),
                BigDecimal.ONE
        ));

        assertThat(buffer.snapshot()).isEmpty();
    }

    @Test
    void concurrentWritesDoNotCorruptCapacityOrContents() throws Exception {
        int capacity = 20;
        int taskCount = 100;
        InMemoryGpsLocationBuffer buffer = bufferWithSize(capacity);
        ExecutorService executor = Executors.newFixedThreadPool(8);
        CountDownLatch start = new CountDownLatch(1);

        try {
            List<Future<Object>> futures = IntStream.range(0, taskCount)
                    .mapToObj(index -> executor.submit(() -> {
                        start.await();
                        buffer.add(location(index));
                        return null;
                    }))
                    .toList();

            start.countDown();
            for (Future<?> future : futures) {
                future.get();
            }

            List<GpsLocation> snapshot = buffer.snapshot();
            assertThat(snapshot).hasSize(capacity);
            assertThat(snapshot).doesNotContainNull();
            assertThat(snapshot).doesNotHaveDuplicates();
        } finally {
            executor.shutdownNow();
        }
    }

    private InMemoryGpsLocationBuffer bufferWithSize(int size) {
        return new InMemoryGpsLocationBuffer(
                properties(size, Duration.ofSeconds(15)),
                Clock.fixed(NOW, ZoneOffset.UTC)
        );
    }

    private GpsProperties properties(int size, Duration maxAge) {
        return GpsPropertiesTestFixture.builder()
                .bufferSize(size)
                .maxAge(maxAge)
                .build();
    }

    private GpsLocation location(int sequence) {
        return new GpsLocation(
                new BigDecimal("37.123456"),
                new BigDecimal("127.123456"),
                Instant.parse("2026-07-29T13:00:00Z").plusSeconds(sequence),
                BigDecimal.valueOf(sequence)
        );
    }
}
