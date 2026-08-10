package com.example.restplace.place.sync;

import com.example.restplace.place.external.koreaexpressway.exception.KoreaExpresswayApiException;
import com.example.restplace.place.external.koreaexpressway.exception.KoreaExpresswayErrorType;
import org.junit.jupiter.api.Test;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.jdbc.CannotGetJdbcConnectionException;

import java.time.Instant;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;

class PlaceSyncCliLauncherTest {

    @Test
    void successfulSyncReturnsZeroAndClosesContext() {
        ConfigurableApplicationContext context = mock(
                ConfigurableApplicationContext.class
        );
        var launcher = new PlaceSyncCliLauncher(arguments -> context);

        int exitCode = launcher.run(new String[]{
                "--sync-korea-expressway"
        });

        assertThat(exitCode).isEqualTo(PlaceSyncCliLauncher.EXIT_SUCCESS);
        verify(context).close();
    }

    @Test
    void successfulDryRunReturnsZero() {
        ConfigurableApplicationContext context = mock(
                ConfigurableApplicationContext.class
        );
        var launcher = new PlaceSyncCliLauncher(arguments -> context);

        int exitCode = launcher.run(new String[]{
                "--sync-korea-expressway",
                "--dry-run"
        });

        assertThat(exitCode).isZero();
    }

    @Test
    void missingApiKeyReturnsNonZero() {
        var launcher = failingLauncher(new IllegalStateException(
                "KOREA_EXPRESSWAY_API_KEY must be configured."
        ));

        assertThat(launcher.run(syncArguments())).isNotZero();
        assertThat(PlaceSyncCliLauncher.failureStage(
                new IllegalStateException(
                        "KOREA_EXPRESSWAY_API_KEY must be configured."
                )
        )).isEqualTo("missing-api-key");
    }

    @Test
    void externalAuthenticationFailureReturnsNonZero() {
        RuntimeException failure = new KoreaExpresswayApiException(
                KoreaExpresswayErrorType.AUTHENTICATION_FAILED,
                1
        );

        assertThat(failingLauncher(failure).run(syncArguments()))
                .isNotZero();
        assertThat(PlaceSyncCliLauncher.failureStage(failure))
                .isEqualTo("external-api-AUTHENTICATION_FAILED");
    }

    @Test
    void externalServerFailureReturnsNonZero() {
        RuntimeException failure = new KoreaExpresswayApiException(
                KoreaExpresswayErrorType.REMOTE_SERVER_ERROR,
                1
        );

        assertThat(failingLauncher(failure).run(syncArguments()))
                .isNotZero();
        assertThat(PlaceSyncCliLauncher.failureStage(failure))
                .isEqualTo("external-api-REMOTE_SERVER_ERROR");
    }

    @Test
    void databaseUpsertFailureReturnsNonZero() {
        PlaceSyncException failure = new PlaceSyncException(
                failedResult(),
                new IllegalStateException("database unavailable")
        );

        assertThat(failingLauncher(failure).run(syncArguments()))
                .isNotZero();
        assertThat(PlaceSyncCliLauncher.failureStage(failure))
                .isEqualTo("database-upsert");
    }

    @Test
    void databaseConnectionFailureReturnsNonZero() {
        RuntimeException failure = new CannotGetJdbcConnectionException(
                "database unavailable"
        );

        assertThat(failingLauncher(failure).run(syncArguments()))
                .isNotZero();
        assertThat(PlaceSyncCliLauncher.failureStage(failure))
                .isEqualTo("database-connection");
    }

    @Test
    void syncDisabledReturnsNonZero() {
        RuntimeException failure = new IllegalStateException(
                "KOREA_EXPRESSWAY_SYNC_ENABLED must be true."
        );

        assertThat(failingLauncher(failure).run(syncArguments()))
                .isNotZero();
        assertThat(PlaceSyncCliLauncher.failureStage(failure))
                .isEqualTo("sync-disabled");
    }

    @Test
    void normalServerArgumentsNeverInvokeSyncLauncher() {
        PlaceSyncCliLauncher.SyncApplicationRunner runner = mock(
                PlaceSyncCliLauncher.SyncApplicationRunner.class
        );
        var launcher = new PlaceSyncCliLauncher(runner);
        String[] normalArguments = {
                "--spring.profiles.active=local"
        };

        assertThat(PlaceSyncCliLauncher.isSyncRequested(normalArguments))
                .isFalse();
        assertThatThrownBy(() -> launcher.run(normalArguments))
                .isInstanceOf(IllegalArgumentException.class);
        verify(runner, never()).run(normalArguments);
    }

    @Test
    void enableFlagAloneDoesNotSelectSyncMode() {
        assertThat(PlaceSyncCliLauncher.isSyncRequested(new String[]{
                "--app.external.korea-expressway.sync-enabled=true"
        })).isFalse();
    }

    private PlaceSyncCliLauncher failingLauncher(RuntimeException failure) {
        return new PlaceSyncCliLauncher(arguments -> {
            throw failure;
        });
    }

    private String[] syncArguments() {
        return new String[]{"--sync-korea-expressway"};
    }

    private PlaceSyncResult failedResult() {
        Instant now = Instant.parse("2026-07-30T00:00:00Z");
        return new PlaceSyncResult(
                "KOREA_EXPRESSWAY",
                false,
                now,
                now,
                false,
                "DATABASE_UPSERT_FAILED",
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
                1,
                1
        );
    }
}
