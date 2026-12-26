package notes;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.List;
import java.util.concurrent.ConcurrentSkipListMap;
import java.util.concurrent.atomic.AtomicLong;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/notes")
public class NotesController {
    public record Note(long id, String title, String body) {}

    private final ConcurrentSkipListMap<Long, Note> notes = new ConcurrentSkipListMap<>();
    private final AtomicLong nextId = new AtomicLong(1);

    @GetMapping
    public List<Note> list() {
        return List.copyOf(notes.values());
    }

    @GetMapping("/{id}")
    public Note get(@PathVariable long id) {
        Note note = notes.get(id);
        if (note == null) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND);
        }
        return note;
    }

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    public Note create(@RequestBody JsonNode input) {
        String title = readString(input, "title");
        String body = readString(input, "body");
        Note note = new Note(nextId.getAndIncrement(), title, body);
        notes.put(note.id(), note);
        return note;
    }

    @PutMapping("/{id}")
    public Note replace(@PathVariable long id, @RequestBody JsonNode input) {
        String title = readString(input, "title");
        String body = readString(input, "body");
        Note note = new Note(id, title, body);
        if (notes.replace(id, note) == null) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND);
        }
        return note;
    }

    @DeleteMapping("/{id}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void delete(@PathVariable long id) {
        if (notes.remove(id) == null) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND);
        }
    }

    private static String readString(JsonNode input, String field) {
        if (!input.path(field).isTextual()) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        }
        return input.get(field).textValue();
    }
}
