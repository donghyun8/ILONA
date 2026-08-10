package com.example.restplace.place.sync;

import com.example.restplace.place.mapper.PlaceUpsertMapper;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

import java.util.List;

@Component
public class PlaceBatchUpsertWriter {

    private final PlaceUpsertMapper mapper;

    public PlaceBatchUpsertWriter(PlaceUpsertMapper mapper) {
        this.mapper = mapper;
    }

    @Transactional
    public List<PlaceUpsertOutcome> writeChunk(
            List<PlaceUpsertCandidate> places
    ) {
        if (places.isEmpty()) {
            return List.of();
        }
        return List.copyOf(mapper.upsertBatch(places));
    }
}
