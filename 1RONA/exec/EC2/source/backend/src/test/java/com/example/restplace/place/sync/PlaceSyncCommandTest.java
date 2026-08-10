package com.example.restplace.place.sync;

import com.example.restplace.place.external.koreaexpressway.KoreaExpresswayProperties;
import org.junit.jupiter.api.Test;
import org.springframework.boot.DefaultApplicationArguments;

import java.net.URI;
import java.time.Duration;
import java.time.Instant;

import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

class PlaceSyncCommandTest {

    private final PlaceSyncService service = mock(PlaceSyncService.class);

    @Test
    void doesNothingDuringNormalServerStartup() {
        var command = new PlaceSyncCommand(
                service,
                properties("", false)
        );

        command.run(new DefaultApplicationArguments());

        verify(service, never()).sync(
                org.mockito.ArgumentMatchers.anyString(),
                org.mockito.ArgumentMatchers.anyBoolean()
        );
    }

    @Test
    void requiresExplicitEnableFlag() {
        var command = new PlaceSyncCommand(
                service,
                properties("test-key", false)
        );

        assertThatThrownBy(() -> command.run(arguments(
                "--sync-korea-expressway"
        ))).isInstanceOf(IllegalStateException.class)
                .hasMessageContaining(
                        "KOREA_EXPRESSWAY_SYNC_ENABLED"
                )
                .hasMessageNotContaining("test-key");
    }

    @Test
    void requiresApiKeyForExplicitSync() {
        var command = new PlaceSyncCommand(
                service,
                properties("", true)
        );

        assertThatThrownBy(() -> command.run(arguments(
                "--sync-korea-expressway"
        ))).isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("KOREA_EXPRESSWAY_API_KEY");
    }

    @Test
    void invokesDryRunOnlyWhenExplicitlyRequested() {
        when(service.sync("KOREA_EXPRESSWAY", true)).thenReturn(
                new PlaceSyncResult(
                        "KOREA_EXPRESSWAY",
                        true,
                        Instant.parse("2026-07-30T00:00:00Z"),
                        Instant.parse("2026-07-30T00:00:01Z"),
                        true,
                        null,
                        1,
                        1,
                        1,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0
                )
        );
        var command = new PlaceSyncCommand(
                service,
                properties("test-key", true)
        );

        command.run(arguments(
                "--sync-korea-expressway",
                "--dry-run"
        ));

        verify(service).sync("KOREA_EXPRESSWAY", true);
    }

    private DefaultApplicationArguments arguments(String... arguments) {
        return new DefaultApplicationArguments(arguments);
    }

    private KoreaExpresswayProperties properties(
            String apiKey,
            boolean syncEnabled
    ) {
        return new KoreaExpresswayProperties(
                URI.create("https://mock.ex"),
                apiKey,
                Duration.ofSeconds(1),
                Duration.ofSeconds(1),
                100,
                100,
                0,
                Duration.ZERO,
                200,
                syncEnabled
        );
    }
}
