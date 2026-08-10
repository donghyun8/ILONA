package com.example.restplace.place.external;

import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class PlaceDataProviderRegistryTest {

    @Test
    void registersOneProvider() {
        PlaceDataProvider provider = provider("ONE");
        var registry = new PlaceDataProviderRegistry(List.of(provider));

        assertThat(registry.getRequired("ONE")).isSameAs(provider);
    }

    @Test
    void registersAndSelectsTwoProviders() {
        PlaceDataProvider first = provider("ONE");
        PlaceDataProvider second = provider("TWO");
        var registry = new PlaceDataProviderRegistry(List.of(first, second));

        assertThat(registry.getRequired("ONE")).isSameAs(first);
        assertThat(registry.getRequired("TWO")).isSameAs(second);
    }

    @Test
    void rejectsDuplicateProviderCodes() {
        assertThatThrownBy(() -> new PlaceDataProviderRegistry(List.of(
                provider("DUPLICATE"),
                provider("DUPLICATE")
        ))).isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("Duplicate place provider code");
    }

    @Test
    void rejectsBlankProviderCode() {
        assertThatThrownBy(() -> new PlaceDataProviderRegistry(List.of(
                provider(" ")
        ))).isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("must not be blank");
    }

    @Test
    void rejectsUnknownProviderCode() {
        var registry = new PlaceDataProviderRegistry(List.of(
                provider("KNOWN")
        ));

        assertThatThrownBy(() -> registry.getRequired("UNKNOWN"))
                .isInstanceOf(IllegalArgumentException.class)
                .hasMessageContaining("Unknown place provider code");
    }

    @Test
    void springContextStartsWithTwoProviderBeans() {
        try (var context = new AnnotationConfigApplicationContext()) {
            context.registerBean(
                    "firstPlaceProvider",
                    PlaceDataProvider.class,
                    () -> provider("ONE")
            );
            context.registerBean(
                    "secondPlaceProvider",
                    PlaceDataProvider.class,
                    () -> provider("TWO")
            );
            context.registerBean(PlaceDataProviderRegistry.class);

            context.refresh();

            PlaceDataProviderRegistry registry = context.getBean(
                    PlaceDataProviderRegistry.class
            );
            assertThat(registry.getRequired("ONE").providerCode())
                    .isEqualTo("ONE");
            assertThat(registry.getRequired("TWO").providerCode())
                    .isEqualTo("TWO");
        }
    }

    private PlaceDataProvider provider(String providerCode) {
        return new PlaceDataProvider() {
            @Override
            public String providerCode() {
                return providerCode;
            }

            @Override
            public PlaceDataBatch collect() {
                return new PlaceDataBatch(
                        List.of(),
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0
                );
            }
        };
    }
}
