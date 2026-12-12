"""Validate an entire UTC date range before running the daily collector."""

from datetime import date, timedelta

from video_serverless.business.oss_access_batches import DayResult, OssAccessBatches


class InvalidBackfill(ValueError):
    pass


def _parse_day(value: object, parameter: str) -> date:
    try:
        if isinstance(value, str):
            day = date.fromisoformat(value)
            if day.isoformat() == value:
                return day
    except ValueError:
        pass
    raise InvalidBackfill(f"{parameter} 必须为有效的 YYYY-MM-DD 日期")


class OssAccessBackfill:
    def __init__(self, *, collector: OssAccessBatches, max_days: int = 31):
        if max_days < 1:
            raise ValueError("OSS access backfill requires a positive max_days")
        self.collector = collector
        self.max_days = max_days

    def run(self, *, start_date: object, end_date: object, force: bool = False) -> dict[date, DayResult]:
        start = _parse_day(start_date, "startDate")
        end = _parse_day(end_date, "endDate")
        if start > end:
            raise InvalidBackfill("startDate 不能晚于 endDate")
        days = (end - start).days + 1
        if days > self.max_days:
            raise InvalidBackfill(f"日期范围不能超过 {self.max_days} 天")
        if not self.collector.is_eligible(end):
            raise InvalidBackfill("日期范围包含未满滞后窗口的 UTC 日期")

        results = {}
        for offset in range(days):
            day = start + timedelta(days=offset)
            try:
                result = self.collector.run_day(day, force_reason="HTTP backfill force=true" if force else None)
            except Exception:
                result = DayResult.FAILED
            results[day] = DayResult.DONE if result == DayResult.DONE else DayResult.FAILED
        return results
