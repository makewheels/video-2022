"""Select the collection date from the original scheduled invocation time."""

from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo

from video_serverless.business.oss_access_batches import DayResult, OssAccessBatches

OSS_ACCESS_DAILY = "oss-access-daily"
OSS_INVENTORY_DAILY = "oss-inventory-daily"
OSS_DAILY_ACTIONS = (OSS_ACCESS_DAILY, OSS_INVENTORY_DAILY)


@dataclass(frozen=True, kw_only=True)
class OssDailyCollection:
    collector: OssAccessBatches
    zone: tzinfo
    lag_days: int

    def run(self, *, trigger_time: object):
        try:
            scheduled = datetime.fromisoformat(trigger_time)
        except (TypeError, ValueError):
            raise ValueError("triggerTime must be an ISO datetime with a timezone") from None
        if scheduled.utcoffset() is None:
            raise ValueError("triggerTime must be an ISO datetime with a timezone")
        day = scheduled.astimezone(self.zone).date() - timedelta(days=self.lag_days)
        result = self.collector.run_scheduled_day(day=day)
        if result != DayResult.DONE:
            raise RuntimeError(f"OSS daily collection failed for {day.isoformat()}")
        return {"date": day.isoformat(), "status": result.value}
