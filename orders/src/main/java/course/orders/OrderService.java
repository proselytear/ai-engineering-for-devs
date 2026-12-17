package course.orders;

import java.util.List;
import java.util.Optional;

import org.springframework.stereotype.Service;

@Service
class OrderService {
    private static final long BOOK_PRICE_MINOR = 1_250L;
    private final InMemoryOrderStore store;

    OrderService(InMemoryOrderStore store) {
        this.store = store;
    }

    Order create(CreateOrder request) {
        long totalMinor = BOOK_PRICE_MINOR * request.quantity();
        return store.save(request.sku(), request.quantity(), totalMinor);
    }

    List<Order> list() {
        return store.findAll();
    }

    Optional<Order> find(long id) {
        return store.find(id);
    }
}
