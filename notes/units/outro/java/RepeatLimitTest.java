package notes;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class RepeatLimitTest extends DeliveryProbe {
    @Test
    void explicitChoiceKeepsLimit() throws Exception {
        seed();
        var calls = new AtomicInteger();
        var stub = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        stub.createContext("/api/chat", exchange -> {
            try (exchange) {
                calls.incrementAndGet();
                exchange.getRequestBody().readAllBytes();
                var body = json.writeValueAsBytes(Map.of("done", true, "done_reason", "stop",
                    "message", Map.of("content", "{\"suggestion\":\"Map\"}")));
                exchange.sendResponseHeaders(200, body.length);
                exchange.getResponseBody().write(body);
            }
        });
        stub.start();
        try {
            var profile = new SearchClient.Profile("C1", "local", "stub", "q", "hint",
                List.of("map", "Map Z", "RoadMap", "Map A"));
            // HTTP-стенд отправляет путь клиента без добавления параметров.
            for (int limit : List.of(2, 1)) {
                var read = new LimitedNotes(limit, path -> {
                    try {
                        return new SearchClient.Page(200, get(path, 200));
                    } catch (InterruptedException e) {
                        throw e;
                    } catch (Exception e) {
                        throw new IOException(e);
                    }
                });
                var client = new SearchClient(read, stub.getAddress().getPort(), Duration.ofSeconds(4));
                String first = "/notes?q=MAP&limit=" + limit;
                String second = "/notes?q=Map&limit=" + limit;
                int before = calls.get();
                sent.clear();
                var off = client.search("MAP", profile, false, true);
                assertEquals("off", off.reason());
                assertEquals(List.of(), off.original().ids());
                assertEquals(List.of(first), sent);
                assertEquals(before, calls.get());
                mark(Map.of("hint", "off", "limit", limit, "model_requests", 0));
                sent.clear();
                var on = client.search("MAP", profile, true, true);
                assertEquals(off.original(), on.original());
                assertEquals("Map", on.suggestion());
                assertEquals(List.of(first), sent);
                assertEquals(before + 1, calls.get());
                mark(Map.of("hint", "offer", "limit", limit, "model_requests", 1));
                // Здесь воспроизводится отдельное согласие человека.
                var chosen = client.choose(on, "Map");
                assertEquals(List.of(first, second), sent);
                assertEquals(before + 1, calls.get());
                assertEquals(get(second, 200), chosen.ids());
                assertEquals(limit == 2 ? List.of(2L, 3L) : List.of(2L), chosen.ids());
                mark(Map.of("hint", "confirmed", "limit", limit, "ids", chosen.ids()));
            }
            mark(Map.of("checked", "U04+C1"));
        } finally {
            stub.stop(0);
        }
    }
}
