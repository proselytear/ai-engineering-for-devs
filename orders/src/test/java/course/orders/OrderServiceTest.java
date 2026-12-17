package course.orders;

import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.stream.LongStream;

import org.junit.jupiter.api.Test;

import static org.assertj.core.api.Assertions.assertThat;

class OrderServiceTest {
    private final OrderService service = new OrderService(new InMemoryOrderStore());

    @Test
    void computesTheTotalInMinorUnitsWithoutIntOverflow() {
        Order order = service.create(new CreateOrder("BOOK", Integer.MAX_VALUE));
        assertThat(order.totalMinor()).isEqualTo(1_250L * Integer.MAX_VALUE);
    }

    @Test
    void simultaneousPurchasesReceiveSeparateIdsAndDoNotOverwriteOneAnother() throws Exception {
        int count = 64;
        var ready = new CountDownLatch(count);
        var start = new CountDownLatch(1);
        try (var pool = Executors.newVirtualThreadPerTaskExecutor()) {
            List<Future<Order>> requests = LongStream.range(0, count)
                    .mapToObj(index -> pool.submit(() -> {
                        ready.countDown();
                        start.await(5, TimeUnit.SECONDS);
                        return service.create(new CreateOrder("BOOK", 2));
                    })).toList();
            assertThat(ready.await(5, TimeUnit.SECONDS)).isTrue();
            start.countDown();
            for (Future<Order> request : requests) {
                Order created = request.get(5, TimeUnit.SECONDS);
                assertThat(service.find(created.id())).contains(created);
            }
        }
        assertThat(service.list()).extracting(Order::id)
                .containsExactlyElementsOf(LongStream.range(41, 41 + count).boxed().toList());
    }
}
