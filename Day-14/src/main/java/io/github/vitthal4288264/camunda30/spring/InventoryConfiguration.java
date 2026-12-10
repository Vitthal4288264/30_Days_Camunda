package io.github.vitthal4288264.camunda30.spring;

import io.github.vitthal4288264.camunda30.order.InMemoryInventory;
import io.github.vitthal4288264.camunda30.order.InventoryService;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * Builds the inventory from the {@code inventory.seed} property, a list such as {@code BOLT-10=100,NUT-20=100}.
 *
 * <p>There is no default here on purpose: {@code application.yaml} holds the value, and an environment variable
 * ({@code INVENTORY_SEED}) can replace it. The stock lives in this one process. Two instances of the application
 * would each sell the same stock, so this is for learning, not for scaling out.
 */
@Configuration(proxyBeanMethods = false)
public class InventoryConfiguration {

    @Bean
    public InventoryService inventoryService(@Value("${inventory.seed}") String seed) {
        return new InMemoryInventory(InMemoryInventory.parseStock(seed));
    }
}
