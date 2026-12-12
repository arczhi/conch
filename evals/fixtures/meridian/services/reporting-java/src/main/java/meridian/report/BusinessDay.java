package meridian.report;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.List;

/**
 * Business-day helpers.
 *
 * Reports cut days in the store's local zone, not in UTC. An entry recorded before the store
 * opens counts for the previous day, and this rule must match the Python side exactly or the two
 */
public final class BusinessDay {

    private BusinessDay() {
    }

    /** Which business day an instant belongs to. */
    public static LocalDate businessDate(Instant at, ZoneId zone, int startHour) {
        if (at == null) {
            throw new IllegalArgumentException("at is required");
        }
        if (startHour < 0 || startHour > 23) {
            throw new IllegalArgumentException("startHour out of range: " + startHour);
        }
        ZonedDateTime local = at.atZone(zone);
        if (local.getHour() < startHour) {
            return local.toLocalDate().minusDays(1);
        }
        return local.toLocalDate();
    }

    /** Start of the business day (local zone). */
    public static ZonedDateTime dayStart(LocalDate day, ZoneId zone, int startHour) {
        return day.atStartOfDay(zone).withHour(startHour);
    }

    /** End of the business day = start of the next one, half-open. */
    public static ZonedDateTime dayEnd(LocalDate day, ZoneId zone, int startHour) {
        return dayStart(day.plusDays(1), zone, startHour);
    }

    /** The UTC [start, end) pair, ready for a query. */
    public static Instant[] dayRangeUtc(LocalDate day, ZoneId zone, int startHour) {
        return new Instant[]{
                dayStart(day, zone, startHour).toInstant(),
                dayEnd(day, zone, startHour).toInstant()
        };
    }

    /** Whether the half-open interval contains this instant. */
    public static boolean inDay(Instant at, LocalDate day, ZoneId zone, int startHour) {
        return businessDate(at, zone, startHour).equals(day);
    }

    /** Count per business day, for range reports. */
    public static java.util.Map<LocalDate, List<Order>> groupByDay(List<Order> orders, ZoneId zone, int startHour) {
        java.util.Map<LocalDate, List<Order>> out = new java.util.TreeMap<>();
        for (Order o : orders) {
            LocalDate day = businessDate(o.createdAt(), zone, startHour);
            out.computeIfAbsent(day, k -> new java.util.ArrayList<>()).add(o);
        }
        return out;
    }
}