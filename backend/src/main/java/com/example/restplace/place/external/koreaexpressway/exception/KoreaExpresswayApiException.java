package com.example.restplace.place.external.koreaexpressway.exception;

public class KoreaExpresswayApiException extends RuntimeException {

    private final KoreaExpresswayErrorType errorType;
    private final int pageNumber;

    public KoreaExpresswayApiException(
            KoreaExpresswayErrorType errorType,
            int pageNumber
    ) {
        super(
                "Korea Expressway API request failed: "
                        + errorType + ", page=" + pageNumber
        );
        this.errorType = errorType;
        this.pageNumber = pageNumber;
    }

    public KoreaExpresswayErrorType errorType() {
        return errorType;
    }

    public int pageNumber() {
        return pageNumber;
    }
}
