package notes;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.net.ProxySelector;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.stream.LongStream;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.test.annotation.DirtiesContext;

import static java.nio.file.StandardOpenOption.APPEND;
import static java.nio.file.StandardOpenOption.CREATE;
import static org.junit.jupiter.api.Assertions.*;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
    properties = "server.address=127.0.0.1")
@DirtiesContext
abstract class DeliveryProbe {
    @LocalServerPort int port;
    final ObjectMapper json = new ObjectMapper();
    final List<String> sent = new ArrayList<>();
    final HttpClient http = HttpClient.newBuilder().proxy(ProxySelector.of(null))
        .connectTimeout(Duration.ofSeconds(3)).build();

    HttpResponse<String> send(String method, String path, String content) throws Exception {
        var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
            .timeout(Duration.ofSeconds(5)).header("Content-Type", "application/json")
            .method(method, content == null ? HttpRequest.BodyPublishers.noBody()
                                            : HttpRequest.BodyPublishers.ofString(content))
            .build();
        return http.send(request, HttpResponse.BodyHandlers.ofString());
    }

    void mark(Map<String, ?> event) throws Exception {
        Files.writeString(Path.of("target/outro.jsonl"), json.writeValueAsString(event) + "\n",
                          CREATE, APPEND);
    }

    List<Long> get(String path, int expectedStatus) throws Exception {
        var reply = send("GET", path, null);
        // Путь берём из запроса, на который пришёл ответ.
        var uri = reply.request().uri();
        String actual = uri.getRawPath() + (uri.getRawQuery() == null ? "" : "?" + uri.getRawQuery());
        sent.add(actual);
        List<Long> ids = new ArrayList<>();
        if (reply.statusCode() == 200) {
            var rows = json.readTree(reply.body());
            assertTrue(rows.isArray(), actual);
            for (var row : rows) {
                var id = row.required("id");
                assertTrue(id.isIntegralNumber() && id.canConvertToLong(), actual);
                ids.add(id.longValue());
            }
        }
        mark(Map.of("sent", actual, "status", reply.statusCode(), "ids", ids));
        assertEquals(path, actual);
        assertEquals(expectedStatus, reply.statusCode(), actual);
        return ids;
    }

    void add(long id, JsonNode note) throws Exception {
        var reply = send("POST", "/notes", note.toString());
        assertEquals(201, reply.statusCode());
        var created = json.readTree(reply.body());
        assertEquals(id, created.required("id").longValue());
        for (String field : List.of("title", "body"))
            assertEquals(note.required(field), created.required(field));
    }

    void seed() throws Exception {
        assertEquals(List.of(), get("/notes", 200));
        int id = 0;
        for (var note : json.readTree(Path.of("outro-notes.json").toFile())) add(++id, note);
        assertEquals(4, id);
    }
}

class FinalDeliveryTest extends DeliveryProbe {
    private void check(String path, Long... ids) throws Exception {
        assertEquals(List.of(ids), get(path, 200), path);
    }

    @Test
    void delivery() throws Exception {
        seed();
        check("/notes", 1L, 2L, 3L, 4L);
        check("/notes?q=Map", 2L, 3L, 4L);
        check("/notes?q=map", 1L);
        check("/notes?q=MAP");
        get("/notes?q=", 400);
        // A. Неудачная замена и неудачное создание не должны изменить данные.
        String blank = "{\"title\":\"  \",\"body\":\"changed\"}";
        assertEquals(400, send("PUT", "/notes/2", blank).statusCode());
        assertEquals(400, send("POST", "/notes", blank).statusCode());
        var original = json.readTree(Path.of("outro-notes.json").toFile());
        var actual = json.readTree(send("GET", "/notes", null).body());
        assertEquals(original.size(), actual.size());
        for (int i = 0; i < original.size(); i++) {
            assertEquals(i + 1, actual.get(i).required("id").longValue());
            for (String key : List.of("title", "body"))
                assertEquals(original.get(i).required(key), actual.get(i).required(key));
        }
        mark(Map.of("checked", "A+B1"));
        if (Files.readString(Path.of("outro-stage.txt")).equals("B")) return;

        check("/notes?q=Map&limit=2", 2L, 3L);
        check("/notes?q=Map&limit=1", 2L);
        check("/notes?limit=1", 1L);
        check("/notes?limit=100", 1L, 2L, 3L, 4L);
        check("/notes?q=MAP&limit=2");
        get("/notes?q=&limit=2", 400);
        for (String invalid : List.of("", "0", "101", "-1", "x", "2.5", "999999999999")) {
            get("/notes?limit=" + invalid, 400);
            get("/notes?q=MAP&limit=" + invalid, 400);
        }
        check("/notes?q=Map", 2L, 3L, 4L);
        // Различаем отсутствие limit и неявное значение 100.
        for (int i = 5; i <= 102; i++)
            add(i, json.createObjectNode().put("title", "Map " + i).put("body", ""));
        assertEquals(LongStream.rangeClosed(2, 101).boxed().toList(),
                     get("/notes?q=Map&limit=100", 200));
        assertEquals(LongStream.rangeClosed(2, 102).boxed().toList(), get("/notes?q=Map", 200));
        mark(Map.of("checked", "C1"));
    }
}
