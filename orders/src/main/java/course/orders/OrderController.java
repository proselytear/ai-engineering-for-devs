package course.orders;

import java.net.URI;
import java.util.List;

import jakarta.validation.Valid;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Positive;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/orders")
class OrderController {
    private final OrderService service;

    OrderController(OrderService service) {
        this.service = service;
    }

    @PostMapping
    public ResponseEntity<Order> create(
            @RequestHeader("X-Request-Id") @Pattern(regexp = "[A-Za-z0-9._-]{1,64}") String requestId,
            @Valid @RequestBody CreateOrder request) {
        Order order = service.create(request);
        return ResponseEntity.created(URI.create("/orders/" + order.id()))
                .header("X-Request-Id", requestId)
                .body(order);
    }

    @GetMapping
    public List<Order> list() {
        return service.list();
    }

    @GetMapping("/{id}")
    public ResponseEntity<Order> find(@PathVariable @Positive long id) {
        return ResponseEntity.of(service.find(id));
    }
}
