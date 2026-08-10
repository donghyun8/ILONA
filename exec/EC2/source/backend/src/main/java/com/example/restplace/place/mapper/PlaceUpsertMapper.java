package com.example.restplace.place.mapper;

import com.example.restplace.place.sync.PlaceUpsertCandidate;
import com.example.restplace.place.sync.PlaceUpsertOutcome;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

import java.util.List;

@Mapper
public interface PlaceUpsertMapper {

    List<PlaceUpsertOutcome> upsertBatch(
            @Param("places") List<PlaceUpsertCandidate> places
    );
}
