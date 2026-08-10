package com.example.restplace.gps.config;

import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.time.Clock;

@Configuration
@EnableConfigurationProperties(GpsProperties.class)
public class GpsConfiguration {

    @Bean
    Clock gpsClock() {
        return Clock.systemUTC();
    }
}
