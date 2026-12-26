package notes;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import static org.springframework.http.MediaType.APPLICATION_JSON;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

class NotesApiTest {
    private final MockMvc api = MockMvcBuilders.standaloneSetup(new NotesController()).build();
    private final ObjectMapper json = new ObjectMapper();

    private String payload(String title, String body) throws Exception {
        return json.writeValueAsString(Map.of("title", title, "body", body));
    }

    private void create(String title, String body) throws Exception {
        api.perform(post("/notes").contentType(APPLICATION_JSON).content(payload(title, body)))
                .andExpect(status().isCreated());
    }

    @Test
    void createsReplacesAndDeletesOnlyTheChosenNote() throws Exception {
        api.perform(get("/notes")).andExpect(jsonPath("$").isEmpty());
        create("Один", "  Текст  ");
        create("Два", "Запись");
        api.perform(get("/notes/1"))
                .andExpect(jsonPath("$.body").value("  Текст  "));
        api.perform(put("/notes/1").contentType(APPLICATION_JSON).content(payload("Три", "")))
                .andExpect(status().isOk());
        api.perform(get("/notes")).andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(2))
                .andExpect(jsonPath("$[0].id").value(1))
                .andExpect(jsonPath("$[0].title").value("Три"))
                .andExpect(jsonPath("$[0].body").value(""))
                .andExpect(jsonPath("$[1].title").value("Два"));
        api.perform(delete("/notes/1")).andExpect(status().isNoContent());
        api.perform(get("/notes/1")).andExpect(status().isNotFound());
        api.perform(delete("/notes/1")).andExpect(status().isNotFound());
        api.perform(put("/notes/1").contentType(APPLICATION_JSON).content(payload("Четыре", "")))
                .andExpect(status().isNotFound());
        api.perform(get("/notes")).andExpect(jsonPath("$.length()").value(1))
                .andExpect(jsonPath("$[0].id").value(2));
    }

    @Test
    void missingOrNonStringFieldsDoNotModifyState() throws Exception {
        create("Исходная", "Текст");
        for (String invalid : new String[] {
                "{}", "{\"title\":\"X\"}", "{\"title\":1,\"body\":\"\"}",
                "{\"title\":\"X\",\"body\":null}"
        }) {
            api.perform(post("/notes").contentType(APPLICATION_JSON).content(invalid))
                    .andExpect(status().isBadRequest());
            api.perform(put("/notes/1").contentType(APPLICATION_JSON).content(invalid))
                    .andExpect(status().isBadRequest());
        }
        api.perform(get("/notes")).andExpect(jsonPath("$.length()").value(1))
                .andExpect(jsonPath("$[0].title").value("Исходная"))
                .andExpect(jsonPath("$[0].body").value("Текст"));
    }
}
