package course.orders;

import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.json.JsonCompareMode;
import org.springframework.test.web.servlet.MockMvc;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest
@AutoConfigureMockMvc
class OrderApiTest {
    private static final String REQUEST = """
            {"sku":"BOOK","quantity":2}
            """;
    private static final String RESULT = """
            {"id":%d,"sku":"BOOK","quantity":2,"totalMinor":2500,"status":"NEW"}
            """;

    @Autowired
    MockMvc http;

    @Test
    void twoIntentionalPurchasesMustRemainDistinct() throws Exception {
        http.perform(get("/orders"))
                .andExpect(status().isOk())
                .andExpect(content().json("[]", JsonCompareMode.STRICT));

        create("r1", 41);
        create("r2", 42);

        http.perform(get("/orders"))
                .andExpect(status().isOk())
                .andExpect(content().json("[" + RESULT.formatted(41) + "," + RESULT.formatted(42) + "]",
                        JsonCompareMode.STRICT));

        // Даже повторный идентификатор HTTP-запроса не задаёт смысл покупки.
        create("r2", 43);
    }

    private void create(String requestId, int id) throws Exception {
        http.perform(post("/orders").header("X-Request-Id", requestId)
                        .contentType(MediaType.APPLICATION_JSON).content(REQUEST))
                .andExpect(status().isCreated())
                .andExpect(header().string("Location", "/orders/" + id))
                .andExpect(header().string("X-Request-Id", requestId))
                .andExpect(content().json(RESULT.formatted(id), JsonCompareMode.STRICT));
        http.perform(get("/orders/{id}", id))
                .andExpect(status().isOk())
                .andExpect(content().json(RESULT.formatted(id), JsonCompareMode.STRICT));
    }

    @Test
    void invalidPayloadsAndMissingRequestIdCannotCreateOrders() throws Exception {
        String before = snapshot();
        for (String invalid : List.of(
                "{}",
                "{",
                "null",
                REQUEST + "{}",
                REQUEST.replace("BOOK", "PEN"),
                REQUEST.replace("2", "0"),
                REQUEST.replace("2", "-2"),
                REQUEST.replace("2", "1.5"),
                REQUEST.replace("2", "2147483648"),
                REQUEST.replace("2", "\"2\""),
                REQUEST.replace("2", "2,\"quantity\":3"),
                REQUEST.replace("2", "2,\"totalMinor\":1"),
                REQUEST.replace("2", "2,\"storeId\":4"))) {
            http.perform(post("/orders").header("X-Request-Id", "bad")
                            .contentType(MediaType.APPLICATION_JSON).content(invalid))
                    .andExpect(status().isBadRequest());
        }
        http.perform(post("/orders").contentType(MediaType.APPLICATION_JSON).content(REQUEST))
                .andExpect(status().isBadRequest());
        http.perform(post("/orders").header("X-Request-Id", "contains space")
                        .contentType(MediaType.APPLICATION_JSON).content(REQUEST))
                .andExpect(status().isBadRequest());
        http.perform(post("/orders").header("X-Request-Id", "r3")
                        .contentType(MediaType.TEXT_PLAIN).content(REQUEST))
                .andExpect(status().isUnsupportedMediaType());
        http.perform(get("/orders")).andExpect(content().json(before, JsonCompareMode.STRICT));
    }

    private String snapshot() throws Exception {
        return http.perform(get("/orders")).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();
    }

    @Test
    void distinguishesInvalidAndUnknownOrderIds() throws Exception {
        http.perform(get("/orders/0")).andExpect(status().isBadRequest());
        http.perform(get("/orders/abc")).andExpect(status().isBadRequest());
        http.perform(get("/orders/999")).andExpect(status().isNotFound());
    }
}
