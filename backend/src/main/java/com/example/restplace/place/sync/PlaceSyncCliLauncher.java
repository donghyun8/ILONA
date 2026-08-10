package com.example.restplace.place.sync;

import com.example.restplace.RestPlaceApplication;
import com.example.restplace.place.external.koreaexpressway.exception.KoreaExpresswayApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.WebApplicationType;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.dao.DataAccessException;

import java.util.Arrays;

public final class PlaceSyncCliLauncher {

    public static final int EXIT_SUCCESS = 0;
    public static final int EXIT_FAILURE = 1;

    private static final Logger log = LoggerFactory.getLogger(
            PlaceSyncCliLauncher.class
    );

    private final SyncApplicationRunner applicationRunner;

    public PlaceSyncCliLauncher() {
        this(PlaceSyncCliLauncher::runSpringApplication);
    }

    PlaceSyncCliLauncher(SyncApplicationRunner applicationRunner) {
        this.applicationRunner = applicationRunner;
    }

    public int run(String[] args) {
        if (!isSyncRequested(args)) {
            throw new IllegalArgumentException(
                    "The sync CLI requires --sync-korea-expressway."
            );
        }
        try (ConfigurableApplicationContext ignored =
                     applicationRunner.run(args)) {
            return EXIT_SUCCESS;
        } catch (RuntimeException exception) {
            log.error(
                    "Korea Expressway synchronization failed: stage={}",
                    failureStage(exception)
            );
            return EXIT_FAILURE;
        }
    }

    public static boolean isSyncRequested(String[] args) {
        return Arrays.stream(args)
                .map(PlaceSyncCliLauncher::optionName)
                .anyMatch(PlaceSyncCommand.SYNC_OPTION::equals);
    }

    static String failureStage(Throwable failure) {
        for (Throwable current = failure;
             current != null;
             current = current.getCause()) {
            if (current instanceof KoreaExpresswayApiException apiFailure) {
                return "external-api-" + apiFailure.errorType();
            }
            if (current instanceof PlaceSyncException) {
                return "database-upsert";
            }
            if (current instanceof DataAccessException
                    || isDatabaseInfrastructureFailure(current)) {
                return "database-connection";
            }
            if (current instanceof IllegalStateException
                    && contains(
                    current.getMessage(),
                    "KOREA_EXPRESSWAY_API_KEY"
            )) {
                return "missing-api-key";
            }
            if (current instanceof IllegalStateException
                    && contains(
                    current.getMessage(),
                    "KOREA_EXPRESSWAY_SYNC_ENABLED"
            )) {
                return "sync-disabled";
            }
        }
        return "internal";
    }

    private static ConfigurableApplicationContext runSpringApplication(
            String[] args
    ) {
        SpringApplication application = new SpringApplication(
                RestPlaceApplication.class
        );
        application.setWebApplicationType(WebApplicationType.NONE);
        application.setRegisterShutdownHook(false);
        return application.run(args);
    }

    private static String optionName(String argument) {
        String withoutPrefix = argument.startsWith("--")
                ? argument.substring(2)
                : argument;
        int equalsIndex = withoutPrefix.indexOf('=');
        return equalsIndex < 0
                ? withoutPrefix
                : withoutPrefix.substring(0, equalsIndex);
    }

    private static boolean contains(String value, String expected) {
        return value != null && value.contains(expected);
    }

    private static boolean isDatabaseInfrastructureFailure(
            Throwable failure
    ) {
        String className = failure.getClass().getName();
        return className.startsWith("org.postgresql.")
                || className.startsWith("org.flywaydb.")
                || className.startsWith("com.zaxxer.hikari.");
    }

    @FunctionalInterface
    interface SyncApplicationRunner {

        ConfigurableApplicationContext run(String[] args);
    }
}
