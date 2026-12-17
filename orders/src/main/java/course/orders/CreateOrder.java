package course.orders;

import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Positive;

public record CreateOrder(
        @NotNull @Pattern(regexp = "BOOK") String sku,
        @Positive int quantity
) {}
