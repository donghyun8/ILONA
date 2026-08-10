package com.example.restplace.gps.cache;

import com.example.restplace.gps.config.GpsProperties;
import com.example.restplace.gps.domain.GpsLocation;
import org.springframework.stereotype.Component;

import java.time.Clock;
import java.time.Instant;
import java.util.ArrayDeque;
import java.util.List;
import java.util.concurrent.locks.ReentrantLock;

@Component
public class InMemoryGpsLocationBuffer implements GpsLocationBuffer {

    private final int maxSize;
    private final java.time.Duration maxAge;
    private final Clock clock;
    private final ArrayDeque<GpsLocation> locations;
    private final ReentrantLock lock = new ReentrantLock();

    public InMemoryGpsLocationBuffer(GpsProperties properties, Clock clock) {
        this.maxSize = properties.bufferSize();
        this.maxAge = properties.maxAge();
        this.clock = clock;
        this.locations = new ArrayDeque<>(maxSize);
    }

    @Override
    public int add(GpsLocation location) {
        lock.lock();
        try {
            removeExpired(clock.instant());
            if (locations.size() >= maxSize) {
                locations.removeFirst();
            }
            locations.addLast(location);
            return locations.size();
        } finally {
            lock.unlock();
        }
    }

    @Override
    public List<GpsLocation> snapshot() {
        lock.lock();
        try {
            removeExpired(clock.instant());
            return List.copyOf(locations);
        } finally {
            lock.unlock();
        }
    }

    private void removeExpired(Instant now) {
        Instant oldestAllowed = now.minus(maxAge);
        locations.removeIf(location -> location.recordedAt().isBefore(oldestAllowed));
    }
}
