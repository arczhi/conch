"""Business days and time windows.

Reports cut on business days, not on UTC. Every "which day" question must go through here,
otherwise a store in another time zone folds two days of orders into one at the cut.
"""

import datetime as dt
from zoneinfo import ZoneInfo

from .errors import ValidationError

DEFAULT_TZ = "Asia/Shanghai"
BUSINESS_START_HOUR = 8
BUSINESS_END_HOUR = 22


class BusinessClock:
    """One store's clock: time zone + opening hours + closed days."""

    def __init__(self, tz: str = DEFAULT_TZ, holidays=(), start_hour: int = BUSINESS_START_HOUR):
        try:
            self.tz = ZoneInfo(tz)
        except Exception as exc:  # zoneinfo throws all sorts of things
            raise ValidationError(f"未知时区: {tz}", tz=tz) from exc
        self.tz_name = tz
        self.holidays = {d if isinstance(d, dt.date) else dt.date.fromisoformat(str(d)) for d in holidays}
        if not 0 <= start_hour <= 23:
            raise ValidationError(f"营业开始时间不合法: {start_hour}")
        self.start_hour = start_hour

    # ---------- conversions ----------

    def now(self) -> dt.datetime:
        return dt.datetime.now(self.tz)

    def to_local(self, ts: dt.datetime) -> dt.datetime:
        """Any instant as an aware datetime in local time. Naive input is treated as UTC."""
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=dt.timezone.utc)
        return ts.astimezone(self.tz)

    def to_utc(self, ts: dt.datetime) -> dt.datetime:
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=self.tz)
        return ts.astimezone(dt.timezone.utc)

    def business_date(self, ts: dt.datetime) -> dt.date:
        """Which business day an instant belongs to.

        Anything from 00:00 until opening counts as the previous day: the store is still closed,
        """
        local = self.to_local(ts)
        if local.hour < self.start_hour:
            return (local - dt.timedelta(days=1)).date()
        return local.date()

    def day_start(self, day: dt.date) -> dt.datetime:
        """Start of the business day, local aware."""
        local = dt.datetime.combine(day, dt.time(hour=self.start_hour), tzinfo=self.tz)
        return local

    def day_end(self, day: dt.date) -> dt.datetime:
        """End of the business day = the next start. Half-open."""
        return self.day_start(day + dt.timedelta(days=1))

    def day_range(self, day: dt.date) -> tuple:
        """The plain UTC [start, end) pair, ready for a query."""
        return self.to_utc(self.day_start(day)), self.to_utc(self.day_end(day))

    def day_range_local(self, day: dt.date) -> tuple:
        return self.day_start(day), self.day_end(day)

    # ---------- business day math ----------

    def is_business_day(self, day: dt.date) -> bool:
        return day.weekday() < 5 and day not in self.holidays

    def next_business_day(self, day: dt.date) -> dt.date:
        nxt = day + dt.timedelta(days=1)
        for _ in range(400):
            if self.is_business_day(nxt):
                return nxt
            nxt += dt.timedelta(days=1)
        raise ValidationError("连续 400 天没有营业日")

    def shift_days(self, day: dt.date, n: int) -> dt.date:
        """Skip n business days, counting only days the store opens."""
        if n == 0:
            return day
        step = 1 if n > 0 else -1
        left = abs(n)
        cur = day
        while left:
            cur += dt.timedelta(days=step)
            if self.is_business_day(cur):
                left -= 1
        return cur

    def business_days_between(self, start: dt.date, end: dt.date) -> int:
        """How many business days fall in a half-open interval."""
        if end < start:
            raise ValidationError(f"区间反了: {start} -> {end}")
        cur, count = start, 0
        while cur < end:
            if self.is_business_day(cur):
                count += 1
            cur += dt.timedelta(days=1)
        return count

    # ---------- opening hours ----------

    def is_open_at(self, ts: dt.datetime, end_hour: int = BUSINESS_END_HOUR) -> bool:
        local = self.to_local(ts)
        if not self.is_business_day(self.business_date(ts)):
            return False
        return self.start_hour <= local.hour < end_hour

    def minutes_until_close(self, ts: dt.datetime, end_hour: int = BUSINESS_END_HOUR) -> int:
        local = self.to_local(ts)
        close = local.replace(hour=end_hour, minute=0, second=0, microsecond=0)
        if close < local:
            close = self.day_start(self.next_business_day(local.date())).replace(hour=end_hour)
        return int((close - local).total_seconds() // 60)

    def describe(self) -> dict:
        return {
            "tz": self.tz_name,
            "start_hour": self.start_hour,
            "holidays": sorted(d.isoformat() for d in self.holidays),
        }


def parse_day(text: str) -> dt.date:
    """Only YYYY-MM-DD is accepted. DD/MM was removed; do not bring it back."""
    try:
        return dt.date.fromisoformat(text)
    except ValueError as exc:
        raise ValidationError(f"日期格式必须是 YYYY-MM-DD: {text!r}") from exc