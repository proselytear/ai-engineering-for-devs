package notes;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.*;
import java.net.http.*;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.CopyOnWriteArrayList;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfSystemProperty;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;

import static java.nio.charset.StandardCharsets.UTF_8;
import static org.junit.jupiter.api.Assertions.*;
import static notes.SearchClient.*;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = {"server.address=127.0.0.1", "spring.main.banner-mode=off", "logging.level.root=WARN"})
@EnabledIfSystemProperty(named = "u04.mode", matches = "replay|live")
class HintIntegrationTest {
    @LocalServerPort int port;
    final ObjectMapper json = new ObjectMapper();
    final HttpClient app = HttpClient.newBuilder().proxy(ProxySelector.of(null)).build();
    final List<String> queries = new ArrayList<>();
    final List<String> posts = new CopyOnWriteArrayList<>();
    final List<Object> events = new ArrayList<>();
    final String good = "{\"suggestion\":\"Расходы\"}";
    volatile String text = good;
    volatile int status = 200;
    volatile boolean delay, partial;
    SearchClient client;
    Profile base;
    String directBody, shownBody;

    private void display(HttpResponse<String> reply) {
        String query = reply.request().uri().getRawQuery();
        if (query != null) assertTrue(query.startsWith("q="));
        queries.add(query == null ? null : URLDecoder.decode(query.substring(2), UTF_8));
        shownBody = reply.body();
    }

    private HttpResponse<String> send(String query, String payload) throws IOException, InterruptedException {
        var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + "/notes" + query))
                .timeout(Duration.ofSeconds(5));
        if (payload != null) request.header("Content-Type","application/json")
                .POST(HttpRequest.BodyPublishers.ofString(payload));
        return app.send(request.build(), HttpResponse.BodyHandlers.ofString(UTF_8));
    }

    private Page get(String q) throws IOException, InterruptedException {
        var response = send(q == null ? "" : "?q=" + URLEncoder.encode(q, UTF_8), null);
        directBody = response.body();
        var ids = new ArrayList<Long>();
        if (response.statusCode() == 200) {
            var rows = json.readTree(response.body());
            assertTrue(rows.isArray());
            for (var row : rows) ids.add(row.required("id").longValue());
        }
        return new Page(response.statusCode(), ids);
    }

    private HttpServer localModel() throws IOException {
        var server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/api/chat", exchange -> {
            try (exchange) {
                posts.add(new String(exchange.getRequestBody().readAllBytes(), UTF_8));
                byte[] data = json.writeValueAsBytes(Map.of("done", !partial,
                        "done_reason", partial ? "length" : "stop", "message", Map.of("content", text)));
                exchange.sendResponseHeaders(status, data.length);
                if (delay) {
                    try { Thread.sleep(2000); }
                    catch (InterruptedException e) { Thread.currentThread().interrupt(); return; }
                }
                exchange.getResponseBody().write(data);
            }
        });
        server.start();
        return server;
    }

    private Result probe(String q, boolean enabled, boolean allowed, Profile p,
                         String reason, int expectedPosts) throws Exception {
        int start = posts.size();
        var expected = get(q); // Независимый прямой GET вне измеряемого вызова.
        queries.clear();
        shownBody = null;
        var result = client.search(q, p, enabled, allowed);
        assertEquals(expected, result.original(), "Изменена выдача приложения");
        if (expected.status() == 200) assertEquals(directBody, shownBody, "Изменено тело GET");
        assertEquals(Collections.singletonList(q), queries, "Лишний GET без согласия");
        if (reason != null) {
            assertEquals(reason, result.reason(), "q=" + q);
            assertEquals(expectedPosts, posts.size() - start, "Число запросов к модели");
            assertEquals(Set.of("offer", "hit").contains(reason) ? "Расходы" : null, result.suggestion());
        }
        System.out.printf("B1 q=%s %s hint=%s POST=%s%n", q, expected, result.reason(),
                expectedPosts < 0 ? "?" : String.valueOf(posts.size() - start));
        return result;
    }

    private void capture(String q, Result result, String choice, Integer calls) throws Exception {
        Page after = choice == null ? null : client.choose(result, choice);
        record Observation(String q, Page original, String reason, String suggestion,
                           String choice, List<String> gets, Page after, Integer modelPosts) {}
        events.add(new Observation(q, result.original(), result.reason(), result.suggestion(),
                choice, List.copyOf(queries), after, calls));
    }

    private void controls() throws Exception {
        String q = "траты";
        assertEquals(new Page(200, List.of(1L, 2L, 3L)), get(null));
        assertEquals(400, get("").status(),
                "В B1 пустой q даёт 400. Сверьте версию приложения в копии до изменения HintRule.");
        assertEquals(new Page(200, List.of()), get(q));
        assertEquals(new Page(200, List.of()), get("расходы"));
        assertEquals(new Page(200, List.of(1L, 2L)), get("Расходы"));
        assertFalse(HintRule.mayAsk("траты", 503, List.of()), "Ошибка GET не означает пустую выдачу");
        assertFalse(HintRule.mayAsk(null, 200, List.of()), "Нет q");
        assertFalse(HintRule.mayAsk("", 200, List.of()), "Пустой q");
        assertTrue(HintRule.mayAsk(" ", 200, List.of()), "Один пробел в q значим для B1");
        for (String initial : new String[]{null, "", "Расходы"}) {
            probe(initial, true, true, base, "skip", 0);
        }
        probe(q, false, true, base, "off", 0);
        var offer = probe(q, true, true, base, "offer", 1);
        capture(q, offer, null, posts.size());
        var payload = json.readTree(posts.get(0));
        JsonNode input = json.readTree(payload.at("/messages/1/content").textValue());
        assertEquals(json.valueToTree(Map.of("q", q, "titles", base.titles())), input);
        assertFalse(payload.has("tools"));
        assertThrows(IllegalArgumentException.class, () -> client.choose(offer, "май"));
        assertEquals(List.of(q), queries);
        var warm = probe(q, true, true, base, "hit", 0);
        capture(q, warm, "Расходы", 0);
        assertEquals(List.of(q, "Расходы"), queries);
        probe(q, false, true, base, "off", 0);
        probe(q, true, false, base, "denied", 0);
        probe(q, true, true, base, "offer", 1);
        probe("суммы", true, true, base, "offer", 1);
        probe(q, true, true, base, "offer", 1);

        // Каждый раз меняется один компонент ключа. Затем возвращаем исходный профиль.
        var changes = List.of("data", "rights", "model", "prompt", "contract", "titles").iterator();
        for (Profile other : List.of(
                new Profile("v2", "r1", base.model(), base.prompt(), "c1", base.titles()),
                new Profile("v1", "r2", base.model(), base.prompt(), "c1", base.titles()),
                new Profile("v1", "r1", "other", base.prompt(), "c1", base.titles()),
                new Profile("v1", "r1", base.model(), base.prompt() + " Кратко.", "c1", base.titles()),
                new Profile("v1", "r1", base.model(), base.prompt(), "c2", base.titles()),
                new Profile("v1", "r1", base.model(), base.prompt(), "c1", base.titles().subList(0, 2)))) {
            System.out.println("Изменение и возврат: " + changes.next());
            probe(q, true, true, other, "offer", 1);
            probe(q, true, true, base, "offer", 1);
        }
        q = "траты?"; // Холодный ключ. Ошибки его не заполняют.
        for (String bad : List.of("текст", "{}", "[]", "{\"suggestion\":4}",
                "{\"suggestion\":\"\"}", "{\"suggestion\":null,\"other\":1}",
                "{\"suggestion\":null,\"suggestion\":\"май\"}", good + "{}")) {
            text = bad;
            probe(q, true, true, base, "invalid", 1);
        }
        text = "{\"suggestion\":null}";
        probe("мартовские расходы и майские поездки", true, true, base, "none", 1);
        text = "{\"suggestion\":\"расходы\"}";
        probe(q, true, true, base, "unmatched", 1);
        text = good;
        partial = true;
        probe(q, true, true, base, "incomplete", 1);
        partial = false;
        status = 403;
        probe(q, true, true, base, "refused", 1);
        status = 429;
        probe(q, true, true, base, "rate", 1);
        status = 503;
        probe(q, true, true, base, "unavailable", 1);
        status = 200;
        delay = true;
        probe(q, true, true, base, "timeout", 1);
    }

    @Test
    void exercise() throws Exception {
        JsonNode cfg = json.readTree(Files.readString(Path.of("u04-input.json")));
        List<String> titles = new ArrayList<>();
        for (JsonNode node : cfg.required("titles")) {
            titles.add(node.textValue());
            String note = json.writeValueAsString(Map.of("title", node, "body", cfg.required("body")));
            assertEquals(201, send("", note).statusCode());
        }
        base = new Profile("v1", "r1", cfg.required("model").textValue(),
                cfg.required("prompt").textValue(), "c1", titles);
        HttpServer stub = localModel();
        try {
            int localPort = stub.getAddress().getPort();
            client = new SearchClient(localNotes(port, this::display), localPort, Duration.ofMillis(900));
            controls();
        } finally {
            stub.stop(0);
        }

        boolean live = "live".equals(System.getProperty("u04.mode"));
        if (cfg.has("replacement")) {
            titles.clear();
            for (var note : cfg.required("replacement")) {
                titles.add(note.required("title").textValue());
                var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port
                                + "/notes/" + titles.size()))
                        .timeout(Duration.ofSeconds(5)).header("Content-Type","application/json")
                        .PUT(HttpRequest.BodyPublishers.ofString(json.writeValueAsString(note))).build();
                assertEquals(200, app.send(request, HttpResponse.BodyHandlers.discarding()).statusCode());
            }
            base = new Profile("v3", "r1", base.model(), base.prompt(), "c1", titles);
        }
        delay = false;
        text = cfg.required("answer").textValue();
        String q = cfg.required("q").textValue();
        HttpServer replay = live ? null : localModel();
        try {
            client = new SearchClient(localNotes(port, this::display), live ? 11434 : replay.getAddress().getPort(),
                    Duration.ofSeconds(live ? 60 : 3));
            int start = posts.size();
            var result = probe(q, true, true, base, null, live ? -1 : 1);
            capture(q, result, cfg.required("choice").textValue(), live ? null : posts.size() - start);
            assertEquals(new Page(200, List.of(1L, 2L, 3L)), get(null));
            Files.writeString(Path.of("target/u04.json"), json.writeValueAsString(events));
        } finally {
            if (replay != null) replay.stop(0);
        }
    }
}
