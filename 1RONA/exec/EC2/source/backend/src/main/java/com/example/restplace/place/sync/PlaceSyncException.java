package com.example.restplace.place.sync;

public class PlaceSyncException extends RuntimeException {

    private final PlaceSyncResult partialResult;

    public PlaceSyncException(
            PlaceSyncResult partialResult,
            RuntimeException cause
    ) {
        super(
                "Place synchronization failed after "
                        + partialResult.upsertedCount() + " upserts.",
                cause
        );
        this.partialResult = partialResult;
    }

    public PlaceSyncResult partialResult() {
        return partialResult;
    }
}
