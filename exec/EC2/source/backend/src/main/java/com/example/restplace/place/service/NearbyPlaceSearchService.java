package com.example.restplace.place.service;

import com.example.restplace.place.mapper.PlaceMapper;
import com.example.restplace.place.query.NearbyPlace;
import com.example.restplace.place.query.NearbyPlaceSearchCondition;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Objects;

@Service
public class NearbyPlaceSearchService {

    private final PlaceMapper placeMapper;

    public NearbyPlaceSearchService(PlaceMapper placeMapper) {
        this.placeMapper = placeMapper;
    }

    public List<NearbyPlace> findNearby(
            NearbyPlaceSearchCondition condition
    ) {
        Objects.requireNonNull(condition, "condition must not be null.");
        return List.copyOf(placeMapper.findNearby(condition));
    }
}
