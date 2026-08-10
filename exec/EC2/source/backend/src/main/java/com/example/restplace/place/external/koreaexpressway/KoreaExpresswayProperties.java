package com.example.restplace.place.external.koreaexpressway;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;
import org.springframework.validation.annotation.Validated;

import java.net.URI;
import java.time.Duration;

@Validated
@ConfigurationProperties(prefix = "app.external.korea-expressway")
public record KoreaExpresswayProperties(
        @DefaultValue("https://data.ex.co.kr")
        @NotNull
        URI baseUrl,
        @DefaultValue("")
        String apiKey,
        @DefaultValue("3s")
        @NotNull
        Duration connectTimeout,
        @DefaultValue("10s")
        @NotNull
        Duration readTimeout,
        @DefaultValue("100")
        @Min(1)
        @Max(1000)
        int pageSize,
        @DefaultValue("100")
        @Min(1)
        @Max(1000)
        int maxPages,
        @DefaultValue("2")
        @Min(0)
        @Max(5)
        int maxRetries,
        @DefaultValue("200ms")
        @NotNull
        Duration retryBackoff,
        @DefaultValue("200")
        @Min(1)
        @Max(500)
        int batchSize,
        @DefaultValue("false")
        boolean syncEnabled
) {

    public KoreaExpresswayProperties {
        apiKey = apiKey == null ? "" : apiKey.trim();
        if (connectTimeout.isNegative() || connectTimeout.isZero()) {
            throw new IllegalArgumentException(
                    "connectTimeout must be positive."
            );
        }
        if (readTimeout.isNegative() || readTimeout.isZero()) {
            throw new IllegalArgumentException(
                    "readTimeout must be positive."
            );
        }
        if (retryBackoff.isNegative()) {
            throw new IllegalArgumentException(
                    "retryBackoff must not be negative."
            );
        }
    }

    public boolean hasApiKey() {
        return !apiKey.isBlank();
    }

    @Override
    public String toString() {
        return "KoreaExpresswayProperties[baseUrl=" + baseUrl
                + ", apiKeyConfigured=" + hasApiKey()
                + ", connectTimeout=" + connectTimeout
                + ", readTimeout=" + readTimeout
                + ", pageSize=" + pageSize
                + ", maxPages=" + maxPages
                + ", maxRetries=" + maxRetries
                + ", retryBackoff=" + retryBackoff
                + ", batchSize=" + batchSize
                + ", syncEnabled=" + syncEnabled + "]";
    }
}
