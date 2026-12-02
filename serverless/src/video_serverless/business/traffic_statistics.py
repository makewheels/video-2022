from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import log10

from video_serverless.ports.traffic_statistics import TrafficReads

MAX_DAYS = 366
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
UNITS = ("B", "KB", "MB", "GB", "TB", "PB", "EB")


def readable_size(size):
    if size <= 0:
        return "0"
    unit = min(int(log10(size) / log10(1024)), len(UNITS) - 1)
    amount = f"{size / 1024**unit:,.2f}".rstrip("0").rstrip(".")
    return f"{amount} {UNITS[unit]}"


@dataclass(frozen=True)
class TrafficStatistics:
    reads: TrafficReads

    def video(self, video_id):
        size = self.reads.video_bytes(video_id)
        return {"videoId": video_id, "trafficConsumeInBytes": size, "trafficConsumeString": readable_size(size)}

    def chart(self, start_ms, end_ms, page=0, page_size=MAX_DAYS):
        if page < 0 or not 1 <= page_size <= MAX_DAYS:
            raise ValueError("Invalid statistics page")
        rows = []
        if start_ms <= end_ms:
            start = EPOCH + timedelta(milliseconds=start_ms)
            end = EPOCH + timedelta(milliseconds=end_ms)
            if (end.date() - start.date()).days >= MAX_DAYS:
                raise ValueError("Too many UTC dates in statistics range")
            if page * page_size <= (end.date() - start.date()).days:
                rows = self.reads.daily_bytes(start, end, page * page_size, page_size)
        return {"xAxis": {"type": "category", "data": [day for day, _ in rows]},
                "yAxis": {"type": "value", "data": [readable_size(size) for _, size in rows]},
                "series": {"type": "bar", "data": [size for _, size in rows],
                           "label": {"show": True, "position": "top"}}}
