package com.example.restplace.place.sync;

import com.example.restplace.place.external.koreaexpressway.KoreaExpresswayProperties;
import com.example.restplace.place.external.koreaexpressway.KoreaExpresswayPlaceNormalizer;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.stereotype.Component;

@Component
public class PlaceSyncCommand implements ApplicationRunner {

    private static final Logger log = LoggerFactory.getLogger(
            PlaceSyncCommand.class
    );
    static final String SYNC_OPTION = "sync-korea-expressway";
    static final String DRY_RUN_OPTION = "dry-run";

    private final PlaceSyncService syncService;
    private final KoreaExpresswayProperties properties;

    public PlaceSyncCommand(
            PlaceSyncService syncService,
            KoreaExpresswayProperties properties
    ) {
        this.syncService = syncService;
        this.properties = properties;
    }

    @Override
    public void run(ApplicationArguments args) {
        if (!args.containsOption(SYNC_OPTION)) {
            return;
        }
        if (!properties.syncEnabled()) {
            throw new IllegalStateException(
                    "KOREA_EXPRESSWAY_SYNC_ENABLED must be true "
                            + "for an explicit synchronization."
            );
        }
        if (!properties.hasApiKey()) {
            throw new IllegalStateException(
                    "KOREA_EXPRESSWAY_API_KEY must be configured "
                            + "for an explicit synchronization."
            );
        }

        boolean dryRun = args.containsOption(DRY_RUN_OPTION);
        PlaceSyncResult result = syncService.sync(
                KoreaExpresswayPlaceNormalizer.SOURCE,
                dryRun
        );
        log.info(
                "Korea Expressway place sync completed: {}",
                result
        );
    }
}
