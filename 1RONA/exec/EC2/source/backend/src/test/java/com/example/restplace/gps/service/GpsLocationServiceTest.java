package com.example.restplace.gps.service;

import com.example.restplace.gps.cache.GpsLocationBuffer;
import com.example.restplace.gps.domain.GpsLocation;
import com.example.restplace.gps.dto.request.GpsLocationRequest;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

import java.math.BigDecimal;
import java.time.Clock;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.atLeastOnce;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class GpsLocationServiceTest {

    private static final Instant NOW = Instant.parse("2026-07-29T13:00:05Z");

    @Test
    void convertsRequestToDomainAndStoresIt() {
        GpsLocationBuffer buffer = mock(GpsLocationBuffer.class);
        GpsLocationService service = service(buffer);
        GpsLocationRequest request = new GpsLocationRequest(
                new BigDecimal("37.123456"),
                new BigDecimal("127.123456"),
                OffsetDateTime.parse("2026-07-29T22:00:05+09:00"),
                new BigDecimal("8.0")
        );
        when(buffer.add(any(GpsLocation.class))).thenReturn(3);

        GpsLocationAcceptance acceptance = service.receive(request);

        GpsLocation stored = captureStored(buffer);
        assertThat(acceptance.bufferedLocationCount()).isEqualTo(3);
        assertThat(stored.latitude()).isEqualByComparingTo("37.123456");
        assertThat(stored.longitude()).isEqualByComparingTo("127.123456");
        assertThat(stored.accuracyMeters()).isEqualByComparingTo("8.0");
    }

    @Test
    void stampsServerReceivedTimeInsteadOfDeviceTime() {
        GpsLocationBuffer buffer = mock(GpsLocationBuffer.class);
        GpsLocationService service = service(buffer);
        when(buffer.add(any(GpsLocation.class))).thenReturn(1);

        GpsLocationAcceptance acceptance = service.receive(
                requestAt(Instant.parse("1970-01-01T00:00:00Z"))
        );

        assertThat(captureStored(buffer).recordedAt()).isEqualTo(NOW);
        assertThat(acceptance.receivedAt()).isEqualTo(NOW);
    }

    @Test
    void acceptsDeviceTimeWithoutRealTimeClock() {
        GpsLocationBuffer buffer = mock(GpsLocationBuffer.class);
        GpsLocationService service = service(buffer);
        when(buffer.add(any(GpsLocation.class))).thenReturn(1);

        assertThat(
                service.receive(
                        requestAt(Instant.parse("1970-01-01T00:00:00Z"))
                ).bufferedLocationCount()
        ).isEqualTo(1);
        assertThat(
                service.receive(requestAt(NOW.plusSeconds(3600)))
                        .bufferedLocationCount()
        ).isEqualTo(1);
        assertThat(
                service.receive(requestAt(NOW.minusSeconds(3600)))
                        .bufferedLocationCount()
        ).isEqualTo(1);
    }

    @Test
    void reportsDeviceClockSkewForDiagnostics() {
        GpsLocationBuffer buffer = mock(GpsLocationBuffer.class);
        GpsLocationService service = service(buffer);
        when(buffer.add(any(GpsLocation.class))).thenReturn(1);

        assertThat(
                service.receive(requestAt(NOW.plusSeconds(12)))
                        .deviceClockSkewSeconds()
        ).isEqualTo(12.0);
        assertThat(
                service.receive(requestAt(NOW.minusSeconds(30)))
                        .deviceClockSkewSeconds()
        ).isEqualTo(-30.0);
        assertThat(
                service.receive(requestAt(NOW)).deviceClockSkewSeconds()
        ).isEqualTo(0.0);
    }

    @Test
    void acceptsRequestWithoutDeviceTime() {
        GpsLocationBuffer buffer = mock(GpsLocationBuffer.class);
        GpsLocationService service = service(buffer);
        when(buffer.add(any(GpsLocation.class))).thenReturn(2);

        GpsLocationAcceptance acceptance = service.receive(
                new GpsLocationRequest(
                        new BigDecimal("37.123456"),
                        new BigDecimal("127.123456"),
                        null,
                        null
                )
        );

        assertThat(acceptance.bufferedLocationCount()).isEqualTo(2);
        assertThat(acceptance.deviceClockSkewSeconds()).isNull();
        assertThat(captureStored(buffer).recordedAt()).isEqualTo(NOW);
    }

    private GpsLocationService service(GpsLocationBuffer buffer) {
        return new GpsLocationService(
                buffer,
                Clock.fixed(NOW, ZoneOffset.UTC)
        );
    }

    private GpsLocation captureStored(GpsLocationBuffer buffer) {
        ArgumentCaptor<GpsLocation> captor =
                ArgumentCaptor.forClass(GpsLocation.class);
        verify(buffer, atLeastOnce()).add(captor.capture());
        return captor.getValue();
    }

    private GpsLocationRequest requestAt(Instant deviceRecordedAt) {
        return new GpsLocationRequest(
                new BigDecimal("37.123456"),
                new BigDecimal("127.123456"),
                deviceRecordedAt.atOffset(ZoneOffset.UTC),
                new BigDecimal("8.0")
        );
    }
}
