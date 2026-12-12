package meridian.report;

import java.time.Instant;

/** The report only cares about these columns; do not put business logic in here. */
public record Order(String id, String status, Instant createdAt, long totalCents, String method) {

    public Order {
        if (id == null || id.isBlank()) {
            throw new IllegalArgumentException("id is required");
        }
        if (createdAt == null) {
            throw new IllegalArgumentException("createdAt is required");
        }
        if (totalCents < 0) {
            throw new IllegalArgumentException("total must not be negative: " + totalCents);
        }
    }

    public boolean paid() {
        return switch (status) {
            case "paid", "picking", "shipped", "completed", "returned" -> true;
            default -> false;
        };
    }
}
