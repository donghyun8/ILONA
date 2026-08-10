package com.example.restplace.place.external;

import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

@Component
public class PlaceDataProviderRegistry {

    private final Map<String, PlaceDataProvider> providers;

    public PlaceDataProviderRegistry(List<PlaceDataProvider> providers) {
        Map<String, PlaceDataProvider> indexed = new LinkedHashMap<>();
        for (PlaceDataProvider provider : providers) {
            String providerCode = requireProviderCode(provider);
            PlaceDataProvider previous = indexed.putIfAbsent(
                    providerCode,
                    provider
            );
            if (previous != null) {
                throw new IllegalArgumentException(
                        "Duplicate place provider code: " + providerCode
                );
            }
        }
        this.providers = Map.copyOf(indexed);
    }

    public PlaceDataProvider getRequired(String providerCode) {
        if (providerCode == null || providerCode.isBlank()) {
            throw new IllegalArgumentException(
                    "providerCode must not be blank."
            );
        }
        String normalized = providerCode.trim();
        PlaceDataProvider provider = providers.get(normalized);
        if (provider == null) {
            throw new IllegalArgumentException(
                    "Unknown place provider code: " + normalized
            );
        }
        return provider;
    }

    private String requireProviderCode(PlaceDataProvider provider) {
        if (provider == null) {
            throw new IllegalArgumentException(
                    "Place provider must not be null."
            );
        }
        String providerCode = provider.providerCode();
        if (providerCode == null || providerCode.isBlank()) {
            throw new IllegalArgumentException(
                    "Place provider code must not be blank."
            );
        }
        return providerCode.trim();
    }
}
