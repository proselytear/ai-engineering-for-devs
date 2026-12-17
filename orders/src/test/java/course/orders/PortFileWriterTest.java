package course.orders;

import java.nio.file.FileAlreadyExistsException;
import java.nio.file.Path;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.boot.WebApplicationType;
import org.springframework.boot.builder.SpringApplicationBuilder;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

class PortFileWriterTest {
    @Test
    void applicationReadyPublishesTheResolvedPortWithoutOpeningASocket(@TempDir Path temp) throws Exception {
        Path file = temp.resolve("attempt 1.port");
        try (var context = new SpringApplicationBuilder(OrdersApplication.class)
                .web(WebApplicationType.NONE)
                .run("--course.port-file=" + file, "--local.server.port=32123")) {
            assertThat(context.isActive()).isTrue();
            assertThat(file).hasContent("32123");
        }
    }

    @Test
    void publishesOnlyThePortAndNeverReplacesAnExistingFile(@TempDir Path temp) throws Exception {
        Path path = temp.resolve("server.port");
        PortFileWriter writer = new PortFileWriter(path);
        writer.publish("31234");
        assertThat(path).hasContent("31234");
        assertThatThrownBy(() -> writer.publish("40000")).isInstanceOf(FileAlreadyExistsException.class);
        assertThat(path).hasContent("31234");
        assertThat(temp).isDirectoryContaining("glob:**/server.port");
        assertThat(temp).isDirectoryNotContaining("glob:**/*.tmp");
    }
}
