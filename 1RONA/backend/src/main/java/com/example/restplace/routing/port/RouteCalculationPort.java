package com.example.restplace.routing.port;

import com.example.restplace.routing.domain.RouteBatchResult;
import com.example.restplace.routing.domain.RouteDestination;
import com.example.restplace.routing.domain.RouteOrigin;

import java.util.List;

public interface RouteCalculationPort {

    RouteBatchResult calculateRoutes(
            RouteOrigin origin,
            List<RouteDestination> destinations
    );
}
