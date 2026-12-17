package course.orders;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;

@Component
@ConditionalOnProperty(name = "course.port-file")
class PortFileWriter {
    private final Path destination;

    PortFileWriter(@Value("${course.port-file}") Path destination) {
        this.destination = destination.toAbsolutePath();
    }

    @EventListener
    void onReady(ApplicationReadyEvent event) throws IOException {
        publish(event.getApplicationContext().getEnvironment().getRequiredProperty("local.server.port"));
    }

    void publish(String port) throws IOException {
        Path temp = Files.createTempFile(destination.getParent(), ".orders-port-", ".tmp");
        try {
            Files.writeString(temp, port);
            // Читатель сразу видит полный номер. Существующий файл не заменяем.
            Files.createLink(destination, temp);
        } finally {
            Files.deleteIfExists(temp);
        }
    }
}
