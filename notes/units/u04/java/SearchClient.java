package notes;

import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.net.ProxySelector;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Consumer;
import static java.nio.charset.StandardCharsets.UTF_8;

/** Однопользовательский клиент. На время поиска снимок заголовков и права фиксированы. */
public final class SearchClient {
    public record Page(int status, List<Long> ids) {}
    @FunctionalInterface
    public interface Notes {
        Page get(String q) throws IOException, InterruptedException;
    }
    public record Profile(String data, String rights, String model, String prompt,
                          String contract, List<String> titles) {
        public Profile { titles = List.copyOf(titles); }
    }
    public record Result(Page original, String reason, String suggestion) {}
    private record Key(String q, Profile profile) {}
    private record Saved(Key key, String suggestion) {}

    private static final ObjectMapper JSON = new ObjectMapper()
            .enable(DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS);
    private static final HttpClient HTTP = HttpClient.newBuilder()
            .proxy(ProxySelector.of(null)).followRedirects(HttpClient.Redirect.NEVER)
            .connectTimeout(Duration.ofSeconds(2)).build();
    private final Notes notes;
    private final URI endpoint;
    private final Duration timeout;
    private Saved last;

    public SearchClient(Notes notes, int localPort, Duration timeout) {
        this.notes = notes;
        this.endpoint = URI.create("http://127.0.0.1:" + localPort + "/api/chat");
        this.timeout = timeout;
    }

    /** Передаём интерфейсу полный исходный ответ до ожидания модели. */
    public static Notes localNotes(int port, Consumer<HttpResponse<String>> display) {
        return q -> {
            String query = q == null ? "" : "?q=" + URLEncoder.encode(q, UTF_8);
            URI address = URI.create("http://127.0.0.1:" + port + "/notes" + query);
            var request = HttpRequest.newBuilder(address).timeout(Duration.ofSeconds(5)).build();
            var response = HTTP.send(request, HttpResponse.BodyHandlers.ofString(UTF_8));
            display.accept(response);
            List<Long> ids = new ArrayList<>();
            if (response.statusCode() == 200) {
                JsonNode rows = JSON.readTree(response.body());
                if (!rows.isArray()) throw new IOException("Ожидался список заметок");
                for (JsonNode row : rows) ids.add(row.required("id").longValue());
            }
            return new Page(response.statusCode(), List.copyOf(ids));
        };
    }

    /** enabled и allowed задаёт приложение. Вход модели не определяет права. */
    public Result search(String q, Profile profile, boolean enabled, boolean allowed)
            throws IOException, InterruptedException {
        Page page = notes.get(q);
        if (!enabled) return new Result(page, "off", null);
        if (!allowed) {
            last = null;
            return new Result(page, "denied", null);
        }
        if (!HintRule.mayAsk(q, page.status(), page.ids())) {
            return new Result(page, "skip", null);
        }
        Key key = new Key(q, profile);
        if (last != null && last.key().equals(key)) {
            return new Result(page, "hit", last.suggestion());
        }
        try {
            HttpResponse<String> reply = generate(q, profile);
            if (reply.statusCode() != 200) {
                String cause = switch (reply.statusCode()) {
                    case 403 -> "refused";
                    case 429 -> "rate";
                    default -> "unavailable";
                };
                return new Result(page, cause, null);
            }
            JsonNode envelope = JSON.readTree(reply.body());
            JsonNode content = envelope.path("message").path("content");
            if (!envelope.path("done").isBoolean() || !envelope.get("done").booleanValue()
                    || !"stop".equals(envelope.path("done_reason").textValue())
                    || !content.isTextual()) return new Result(page, "incomplete", null);
            JsonNode answer = JSON.readTree(content.textValue());
            if (!answer.isObject() || answer.size() != 1 || !answer.has("suggestion")) {
                return new Result(page, "invalid", null);
            }
            JsonNode value = answer.get("suggestion");
            if (value.isNull()) return new Result(page, "none", null);
            if (!value.isTextual() || value.textValue().isEmpty()) {
                return new Result(page, "invalid", null);
            }
            if (!HintRule.matches(value.textValue(), profile.titles())) {
                return new Result(page, "unmatched", null);
            }
            last = new Saved(key, value.textValue());
            return new Result(page, "offer", value.textValue());
        } catch (TimeoutException e) {
            return new Result(page, "timeout", null);
        } catch (ExecutionException e) {
            return new Result(page, e.getCause() instanceof HttpTimeoutException
                    ? "timeout" : "unavailable", null);
        } catch (IOException e) {
            return new Result(page, "invalid", null);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return new Result(page, "interrupted", null);
        }
    }

    /** Вызвать отдельно по решению человека. Второй GET не порождает подсказок. */
    public Page choose(Result offered, String selected) throws IOException, InterruptedException {
        if (selected == null || !selected.equals(offered.suggestion())) {
            throw new IllegalArgumentException("Выберите именно показанную подсказку");
        }
        return notes.get(selected);
    }

    private HttpResponse<String> generate(String q, Profile profile)
            throws IOException, InterruptedException, ExecutionException, TimeoutException {
        String data = JSON.writeValueAsString(Map.of("q", q, "titles", profile.titles()));
        var payload = Map.of("model", profile.model(), "stream", false, "think", false,
                "format", "json", "options", Map.of("temperature", 0, "num_predict", 80),
                "messages", List.of(Map.of("role", "system", "content", profile.prompt()),
                                    Map.of("role", "user", "content", data)));
        var request = HttpRequest.newBuilder(endpoint).timeout(timeout)
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofByteArray(JSON.writeValueAsBytes(payload))).build();
        var pending = HTTP.sendAsync(request, HttpResponse.BodyHandlers.ofString(UTF_8));
        try {
            return pending.get(timeout.toMillis(), TimeUnit.MILLISECONDS);
        } finally {
            if (!pending.isDone()) pending.cancel(true);
        }
    }
}
