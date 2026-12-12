package meridian.report;

import java.time.LocalDate;
import java.time.ZoneId;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * Single-day summary.
 *
 * Only paid orders count; cancelled and draft ones are not revenue.
 * Refunds do not reduce revenue, they are listed on their own - that is the finance definition,
 */
public final class DailyReport {

    private final LocalDate day;
    private final List<Order> orders;

    public DailyReport(LocalDate day, List<Order> orders) {
        this.day = day;
        this.orders = List.copyOf(orders);
    }

    public static DailyReport of(List<Order> all, LocalDate day, ZoneId zone, int startHour) {
        List<Order> todays = all.stream()
                .filter(o -> BusinessDay.businessDate(o.createdAt(), zone, startHour).equals(day))
                .filter(Order::paid)
                .toList();
        return new DailyReport(day, todays);
    }

    public LocalDate day() {
        return day;
    }

    public int count() {
        return orders.size();
    }

    public long totalCents() {
        return orders.stream().mapToLong(Order::totalCents).sum();
    }

    public double averageCents() {
        return count() == 0 ? 0.0 : (double) totalCents() / count();
    }

    public Map<String, Long> byMethod() {
        Map<String, Long> out = new TreeMap<>();
        for (Order o : orders) {
            out.merge(o.method(), o.totalCents(), Long::sum);
        }
        return out;
    }

    public String formatted() {
        long cents = totalCents();
        return String.format("%s orders=%d total=%d.%02d", day, count(), cents / 100, Math.abs(cents % 100));
    }
}
