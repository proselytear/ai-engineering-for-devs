package course.orders;

public record Order(long id, String sku, int quantity, long totalMinor, String status) {}
