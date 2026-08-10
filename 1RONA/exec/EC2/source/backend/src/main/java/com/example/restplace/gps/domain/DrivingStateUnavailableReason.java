package com.example.restplace.gps.domain;

public enum DrivingStateUnavailableReason {
    NO_RECENT_POINTS,
    INSUFFICIENT_POINTS,
    INSUFFICIENT_OBSERVATION_TIME,
    ALL_POINTS_LOW_ACCURACY,
    NO_VALID_SEGMENTS
}
