package notes;

import java.io.IOException;
import java.net.URLEncoder;
import java.util.Objects;

import static java.nio.charset.StandardCharsets.UTF_8;

/** Одна операция поиска. При выборе подсказки меняется только q. */
public record LimitedNotes(int limit, Transport http) implements SearchClient.Notes {
    @FunctionalInterface
    public interface Transport {
        SearchClient.Page get(String path) throws IOException, InterruptedException;
    }

    public LimitedNotes {
        if (limit < 1 || limit > 100) throw new IllegalArgumentException("limit: 1..100");
        Objects.requireNonNull(http);
    }

    @Override
    public SearchClient.Page get(String q) throws IOException, InterruptedException {
        String filter = q == null ? "" : "q=" + URLEncoder.encode(q, UTF_8) + "&";
        return http.get("/notes?" + filter + "limit=" + limit);
    }
}
