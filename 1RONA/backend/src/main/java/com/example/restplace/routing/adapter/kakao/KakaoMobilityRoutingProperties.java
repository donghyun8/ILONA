package com.example.restplace.routing.adapter.kakao;

import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotNull;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.bind.DefaultValue;
import org.springframework.validation.annotation.Validated;

import java.net.URI;
import java.time.Duration;

@Validated
@ConfigurationProperties(prefix = "app.routing.kakao")
public record KakaoMobilityRoutingProperties(
        @DefaultValue("https://apis-navi.kakaomobility.com")
        @NotNull
        URI baseUrl,
        @DefaultValue("")
        String restApiKey,
        @DefaultValue("3s")
        @NotNull
        Duration connectTimeout,
        @DefaultValue("8s")
        @NotNull
        Duration readTimeout,
        @DefaultValue("5")
        @Min(1)
        @Max(5)
        int maxDestinations,
        @DefaultValue("10000")
        @Min(1)
        @Max(10000)
        int radiusMeters,
        @DefaultValue("TIME")
        @NotNull
        KakaoRoutingPriority priority
) {

    public KakaoMobilityRoutingProperties {
        restApiKey = restApiKey == null ? "" : restApiKey.trim();
        if (baseUrl == null
                || !baseUrl.isAbsolute()
                || baseUrl.getHost() == null
                || (!"http".equalsIgnoreCase(baseUrl.getScheme())
                && !"https".equalsIgnoreCase(baseUrl.getScheme()))) {
            throw new IllegalArgumentException(
                    "baseUrl must be an absolute HTTP(S) URI."
            );
        }
        requirePositive(connectTimeout, "connectTimeout");
        requirePositive(readTimeout, "readTimeout");
    }

    public boolean hasApiKey() {
        return !restApiKey.isBlank();
    }

    @Override
    public String toString() {
        return "KakaoMobilityRoutingProperties[baseUrl=" + baseUrl
                + ", apiKeyConfigured=" + hasApiKey()
                + ", connectTimeout=" + connectTimeout
                + ", readTimeout=" + readTimeout
                + ", maxDestinations=" + maxDestinations
                + ", radiusMeters=" + radiusMeters
                + ", priority=" + priority + "]";
    }

    private static void requirePositive(Duration value, String fieldName) {
        if (value == null || value.isNegative() || value.isZero()) {
            throw new IllegalArgumentException(
                    fieldName + " must be positive."
            );
        }
    }
}
