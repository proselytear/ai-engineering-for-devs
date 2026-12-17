package course.orders;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import org.springframework.stereotype.Component;

@Component
class InMemoryOrderStore {
    private final Map<Long, Order> orders = new LinkedHashMap<>();
    private long nextId = 41;

    synchronized Order save(String sku, int quantity, long totalMinor) {
        Order order = new Order(nextId++, sku, quantity, totalMinor, "NEW");
        orders.put(order.id(), order);
        return order;
    }

    synchronized List<Order> findAll() {
        return List.copyOf(orders.values());
    }

    synchronized Optional<Order> find(long id) {
        return Optional.ofNullable(orders.get(id));
    }
}
