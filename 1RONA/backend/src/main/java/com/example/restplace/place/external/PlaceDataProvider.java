package com.example.restplace.place.external;

public interface PlaceDataProvider {

    String providerCode();

    PlaceDataBatch collect();
}
