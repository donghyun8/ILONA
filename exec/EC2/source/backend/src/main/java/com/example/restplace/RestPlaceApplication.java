package com.example.restplace;

import com.example.restplace.place.sync.PlaceSyncCliLauncher;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
public class RestPlaceApplication {

    public static void main(String[] args) {
        if (PlaceSyncCliLauncher.isSyncRequested(args)) {
            int exitCode = new PlaceSyncCliLauncher().run(args);
            System.exit(exitCode);
        }
        SpringApplication.run(RestPlaceApplication.class, args);
    }
}
