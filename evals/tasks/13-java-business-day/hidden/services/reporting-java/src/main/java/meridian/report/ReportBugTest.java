package meridian.report;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneId;

/** Only the business-day assertions; no dependency on the other test classes. */
public final class ReportBugTest {

    private static int checks = 0;
    private static int failures = 0;

    private static void check(boolean cond, String what) {
        checks++;
        if (!cond) {
            failures++;
            System.err.println("FAIL: " + what);
        }
    }

    private static Instant local(String iso) {
        return java.time.LocalDateTime.parse(iso).atZone(ZoneId.of("Asia/Shanghai")).toInstant();
    }

    public static void main(String[] args) {
        ZoneId sh = ZoneId.of("Asia/Shanghai");

        check(BusinessDay.businessDate(local("2026-12-12T03:00"), sh, 8).equals(LocalDate.of(2026, 12, 11)),
                "03:00 belongs to 12-11");
        check(BusinessDay.businessDate(local("2026-12-12T09:00"), sh, 8).equals(LocalDate.of(2026, 12, 12)),
                "09:00 belongs to 12-12");
        check(BusinessDay.businessDate(local("2026-12-13T02:00"), sh, 8).equals(LocalDate.of(2026, 12, 12)),
                "02:00 next calendar day belongs to 12-12");

        Instant[] range = BusinessDay.dayRangeUtc(LocalDate.of(2026, 12, 12), sh, 8);
        check(range[1].toEpochMilli() - range[0].toEpochMilli() == 86_400_000L, "range is 24h");

        if (failures > 0) {
            System.err.printf("%d/%d checks failed%n", failures, checks);
            System.exit(1);
        }
        System.out.printf("report bug test: %d checks passed%n", checks);
    }
}
