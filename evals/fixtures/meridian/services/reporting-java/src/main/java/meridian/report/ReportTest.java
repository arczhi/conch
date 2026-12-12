package meridian.report;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;
import java.util.List;

/**
 * Tests for the report module. No JUnit: this is a small utility jar and its own assertions are
 * enough, and CI does not have to pull another dependency.
 */
public final class ReportTest {

    private static int checks = 0;
    private static int failures = 0;

    private static void check(boolean cond, String what) {
        checks++;
        if (!cond) {
            failures++;
            System.err.println("FAIL: " + what);
        }
    }

    private static void eq(Object got, Object want, String what) {
        checks++;
        if (!java.util.Objects.equals(got, want)) {
            failures++;
            System.err.println("FAIL: " + what + " (got " + got + ", want " + want + ")");
        }
    }

    private static Instant local(String iso) {
        // input looks like 2026-12-12T09:00, interpreted at +08:00
        return java.time.LocalDateTime.parse(iso).atZone(ZoneId.of("Asia/Shanghai")).toInstant();
    }

    private static final ZoneId SH = ZoneId.of("Asia/Shanghai");

    static void testBusinessDate() {
        eq(BusinessDay.businessDate(local("2026-12-12T03:00"), SH, 8), LocalDate.of(2026, 12, 11),
                "3am belongs to previous business day");
        eq(BusinessDay.businessDate(local("2026-12-12T09:00"), SH, 8), LocalDate.of(2026, 12, 12),
                "9am belongs to today");
        eq(BusinessDay.businessDate(local("2026-12-12T08:00"), SH, 8), LocalDate.of(2026, 12, 12),
                "opening hour is today");
    }

    static void testDayRangeIsUtc() {
        Instant[] range = BusinessDay.dayRangeUtc(LocalDate.of(2026, 12, 12), SH, 8);
        eq(range[0].toString(), "2026-12-12T00:00:00Z", "range start in utc");
        eq(range[1].toString(), "2026-12-13T00:00:00Z", "range end in utc");
        check(range[1].toEpochMilli() - range[0].toEpochMilli() == 86_400_000L, "range is 24h");
    }

    static void testInDay() {
        check(BusinessDay.inDay(local("2026-12-12T23:30"), LocalDate.of(2026, 12, 12), SH, 8), "23:30 same day");
        check(BusinessDay.inDay(local("2026-12-13T02:00"), LocalDate.of(2026, 12, 12), SH, 8), "2am next calendar day");
        check(!BusinessDay.inDay(local("2026-12-12T07:59"), LocalDate.of(2026, 12, 12), SH, 8), "before opening");
    }

    static void testReportCountsPaidOnly() {
        List<Order> orders = List.of(
                new Order("o1", "completed", local("2026-12-12T10:00"), 1000, "cash"),
                new Order("o2", "cancelled", local("2026-12-12T11:00"), 2000, "cash"),
                new Order("o3", "paid", local("2026-12-12T12:00"), 3000, "card"));
        DailyReport r = DailyReport.of(orders, LocalDate.of(2026, 12, 12), SH, 8);
        eq(r.count(), 2, "cancelled excluded");
        eq(r.totalCents(), 4000L, "total of paid only");
    }

    static void testReportAcrossMidnight() {
        List<Order> orders = List.of(
                new Order("o1", "paid", local("2026-12-13T01:00"), 500, "cash"),
                new Order("o2", "paid", local("2026-12-12T15:00"), 700, "cash"));
        eq(DailyReport.of(orders, LocalDate.of(2026, 12, 12), SH, 8).count(), 2,
                "1am next day counts to 12-12");
        eq(DailyReport.of(orders, LocalDate.of(2026, 12, 13), SH, 8).count(), 0,
                "12-13 has nothing");
    }

    static void testByMethod() {
        List<Order> orders = List.of(
                new Order("o1", "paid", local("2026-12-12T10:00"), 1000, "cash"),
                new Order("o2", "paid", local("2026-12-12T11:00"), 500, "cash"),
                new Order("o3", "paid", local("2026-12-12T12:00"), 700, "card"));
        DailyReport r = DailyReport.of(orders, LocalDate.of(2026, 12, 12), SH, 8);
        eq(r.byMethod().get("cash"), 1500L, "cash total");
        eq(r.byMethod().get("card"), 700L, "card total");
    }

    static void testAverage() {
        List<Order> orders = List.of(
                new Order("o1", "paid", local("2026-12-12T10:00"), 1000, "cash"),
                new Order("o2", "paid", local("2026-12-12T11:00"), 2001, "cash"));
        DailyReport r = DailyReport.of(orders, LocalDate.of(2026, 12, 12), SH, 8);
        eq(r.averageCents(), 1500.5, "average");
    }

    static void testEmptyDay() {
        DailyReport r = DailyReport.of(List.of(), LocalDate.of(2026, 12, 12), SH, 8);
        eq(r.count(), 0, "empty count");
        eq(r.totalCents(), 0L, "empty total");
        eq(r.averageCents(), 0.0, "empty average");
    }

    static void testGroupByDay() {
        List<Order> orders = List.of(
                new Order("o1", "paid", local("2026-12-12T10:00"), 100, "cash"),
                new Order("o2", "paid", local("2026-12-13T01:00"), 200, "cash"),
                new Order("o3", "paid", local("2026-12-13T10:00"), 300, "cash"));
        var grouped = BusinessDay.groupByDay(orders, SH, 8);
        eq(grouped.get(LocalDate.of(2026, 12, 12)).size(), 2, "12-12 has two");
        eq(grouped.get(LocalDate.of(2026, 12, 13)).size(), 1, "12-13 has one");
    }

    static void testInvalidInputs() {
        try {
            BusinessDay.businessDate(null, SH, 8);
            check(false, "null instant should throw");
        } catch (IllegalArgumentException expected) {
            check(true, "null instant");
        }
        try {
            BusinessDay.businessDate(local("2026-12-12T10:00"), SH, 25);
            check(false, "startHour 25 should throw");
        } catch (IllegalArgumentException expected) {
            check(true, "startHour out of range");
        }
        try {
            new Order("", "paid", local("2026-12-12T10:00"), 1, "cash");
            check(false, "empty id should throw");
        } catch (IllegalArgumentException expected) {
            check(true, "empty id");
        }
    }

    public static void main(String[] args) {
        testBusinessDate();
        testDayRangeIsUtc();
        testInDay();
        testReportCountsPaidOnly();
        testReportAcrossMidnight();
        testByMethod();
        testAverage();
        testEmptyDay();
        testGroupByDay();
        testInvalidInputs();

        if (failures > 0) {
            System.err.printf("%d/%d checks failed%n", failures, checks);
            System.exit(1);
        }
        System.out.printf("report: %d checks passed%n", checks);
    }
}