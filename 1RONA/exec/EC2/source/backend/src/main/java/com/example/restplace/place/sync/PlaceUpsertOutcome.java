package com.example.restplace.place.sync;

public record PlaceUpsertOutcome(
        String externalPlaceId,
        boolean inserted
) {
}
