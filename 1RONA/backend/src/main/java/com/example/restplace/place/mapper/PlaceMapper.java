package com.example.restplace.place.mapper;

import com.example.restplace.place.query.NearbyPlace;
import com.example.restplace.place.query.NearbyPlaceSearchCondition;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Param;

import java.util.List;

@Mapper
public interface PlaceMapper {

    List<NearbyPlace> findNearby(
            @Param("condition") NearbyPlaceSearchCondition condition
    );
}
