package com.example.restplace.gps.cache;

import com.example.restplace.gps.domain.GpsLocation;

import java.util.List;

public interface GpsLocationBuffer {

    int add(GpsLocation location);

    List<GpsLocation> snapshot();
}
