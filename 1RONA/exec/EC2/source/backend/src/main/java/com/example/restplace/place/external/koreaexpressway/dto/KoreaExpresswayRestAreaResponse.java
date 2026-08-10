package com.example.restplace.place.external.koreaexpressway.dto;

import java.util.List;

public record KoreaExpresswayRestAreaResponse(
        Integer count,
        List<KoreaExpresswayRestAreaItem> list,
        Integer pageNo,
        Integer numOfRows,
        Integer pageSize,
        String message,
        String code
) {

    public KoreaExpresswayRestAreaResponse {
        list = list == null ? List.of() : List.copyOf(list);
    }
}
