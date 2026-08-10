package com.example.restplace.common.exception;

import com.example.restplace.common.response.ErrorResponse;
import com.example.restplace.recommendation.exception.RoutingUnavailableException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.validation.FieldError;
import org.springframework.web.HttpMediaTypeNotSupportedException;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.servlet.NoHandlerFoundException;
import org.springframework.web.servlet.resource.NoResourceFoundException;
import tools.jackson.core.JacksonException;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

@RestControllerAdvice
public class GlobalExceptionHandler {

    @ExceptionHandler(MethodArgumentNotValidException.class)
    ResponseEntity<ErrorResponse> handleValidationException(MethodArgumentNotValidException exception) {
        Map<String, Object> details = new LinkedHashMap<>();
        exception.getBindingResult()
                .getFieldErrors()
                .forEach(fieldError -> details.putIfAbsent(
                        fieldError.getField(),
                        validationMessage(fieldError)
                ));

        ErrorResponse response = ErrorResponse.of(
                "VALIDATION_ERROR",
                "요청 값이 올바르지 않습니다.",
                details
        );

        return ResponseEntity.badRequest().body(response);
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    ResponseEntity<ErrorResponse> handleUnreadableMessage(HttpMessageNotReadableException exception) {
        ErrorResponse response = ErrorResponse.of(
                "MALFORMED_REQUEST",
                "요청 본문을 읽을 수 없습니다.",
                malformedMessageDetails(exception)
        );

        return ResponseEntity.badRequest().body(response);
    }

    @ExceptionHandler(HttpMediaTypeNotSupportedException.class)
    ResponseEntity<ErrorResponse> handleUnsupportedMediaType(
            HttpMediaTypeNotSupportedException exception
    ) {
        ErrorResponse response = ErrorResponse.of(
                "UNSUPPORTED_MEDIA_TYPE",
                "지원하지 않는 Content-Type입니다."
        );

        return ResponseEntity.status(HttpStatus.UNSUPPORTED_MEDIA_TYPE).body(response);
    }

    @ExceptionHandler(HttpRequestMethodNotSupportedException.class)
    ResponseEntity<ErrorResponse> handleMethodNotSupported(
            HttpRequestMethodNotSupportedException exception
    ) {
        ErrorResponse response = ErrorResponse.of(
                "METHOD_NOT_ALLOWED",
                "지원하지 않는 HTTP 메서드입니다."
        );

        return ResponseEntity.status(HttpStatus.METHOD_NOT_ALLOWED).body(response);
    }

    @ExceptionHandler({NoResourceFoundException.class, NoHandlerFoundException.class})
    ResponseEntity<ErrorResponse> handleNotFound(Exception exception) {
        ErrorResponse response = ErrorResponse.of(
                "NOT_FOUND",
                "요청한 리소스를 찾을 수 없습니다."
        );

        return ResponseEntity.status(HttpStatus.NOT_FOUND).body(response);
    }

    @ExceptionHandler(RoutingUnavailableException.class)
    ResponseEntity<ErrorResponse> handleRoutingUnavailable(
            RoutingUnavailableException exception
    ) {
        ErrorResponse response = ErrorResponse.of(
                "ROUTING_UNAVAILABLE",
                "경로 정보를 일시적으로 조회할 수 없습니다."
        );

        return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE)
                .body(response);
    }

    @ExceptionHandler(Exception.class)
    ResponseEntity<ErrorResponse> handleUnexpectedException(Exception exception) {
        ErrorResponse response = ErrorResponse.of(
                "INTERNAL_SERVER_ERROR",
                "서버 내부 오류가 발생했습니다."
        );

        return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR).body(response);
    }

    private String validationMessage(FieldError fieldError) {
        return fieldError.getDefaultMessage() == null
                ? "올바르지 않은 값입니다."
                : fieldError.getDefaultMessage();
    }

    private Map<String, Object> malformedMessageDetails(
            HttpMessageNotReadableException exception
    ) {
        Throwable cause = exception;
        while (cause != null) {
            if (cause instanceof JacksonException jacksonException) {
                List<JacksonException.Reference> path = jacksonException.getPath();
                if (!path.isEmpty() && path.getLast().getPropertyName() != null) {
                    return Map.of(
                            path.getLast().getPropertyName(),
                            "올바른 JSON 값이 아닙니다."
                    );
                }
            }
            cause = cause.getCause();
        }
        return Map.of();
    }
}
