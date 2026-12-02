from datetime import UTC, datetime, timedelta, timezone
from unittest.mock import Mock

import pytest
from starlette.testclient import TestClient
from test_user_mongo_reads import isolated_database as isolated_database

from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.backend_bootstrap import build_backend_application
from video_serverless.business.traffic_statistics import MAX_DAYS, TrafficStatistics
from video_serverless.traffic_statistics_application import DAILY, VIDEO

DAY_MS = 86_400_000


def backend(provider, **options):
    return build_backend_application(provider, None, profile="prod", local_clock=datetime.now,
                                     display_timezone=timezone(timedelta(hours=-7)), worker=1, datacenter=1, **options)


def test_statistics_disabled_by_default():
    with TestClient(create_user_asgi(backend(lambda: pytest.fail("unexpected database access")))) as client:
        for path in (VIDEO, DAILY):
            assert client.get(path).status_code == 404


def test_range_and_page_bounds_before_query():
    reads = Mock()
    stats = TrafficStatistics(reads)
    for args in [(0, DAY_MS * MAX_DAYS), (0, 0, -1), (0, 0, 0, 0), (0, 0, 0, MAX_DAYS + 1)]:
        with pytest.raises(ValueError):
            stats.chart(*args)
    assert stats.chart(1, 0)["series"]["data"] == []
    assert stats.chart(0, 0, 2)["series"]["data"] == []
    reads.daily_bytes.assert_not_called()
    reads.daily_bytes.return_value = []
    stats.chart(0, DAY_MS * MAX_DAYS - 1)
    reads.daily_bytes.assert_called_once()


def test_m063_http_statistics(isolated_database):
    # Signed bytes and original instants from M063, deliberately out of time order.
    logs = [("green", 1073741824, "2026-03-02T01:00:00Z"), ("red", -1, "2026-03-01T16:00:00Z"),
            ("red", 1, "2026-03-02T00:00:00Z"), ("green", 0, "2026-03-02T01:00:00Z"),
            ("red", 1, "2026-03-01T15:59:59.999Z"), ("blue", 32212254, "2026-03-01T23:59:59.999Z")]
    collection = isolated_database.fileAccessLog
    collection.insert_many([{"videoId": video, "size": size, "createTime": datetime.fromisoformat(instant)}
                            for video, size, instant in logs])
    with TestClient(create_user_asgi(backend(lambda: isolated_database, traffic_statistics=True))) as client:
        def chart(start, end, **page):
            params = {"startTime": start, "endTime": end, **page}
            return client.get(DAILY, params=params).json()["data"]

        midnight = int(datetime(2026, 3, 2, tzinfo=UTC).timestamp()) * 1000
        start, end = midnight - 8 * 3_600_000 - 1, midnight + 3_600_000
        result = chart(start, end)
        assert result == {"xAxis": {"type": "category", "data": ["2026-03-01", "2026-03-02"]},
                          "yAxis": {"type": "value", "data": ["30.72 MB", "1 GB"]},
                          "series": {"type": "bar", "label": {"show": True, "position": "top"},
                                     "data": [32212254, 1073741825]}}
        assert chart(start, end, page=1, pageSize=1)["series"]["data"] == [1073741825]
        assert chart(start + 1, start + 1)["series"]["data"] == [-1]
        assert chart(midnight - 1, midnight)["series"]["data"] == [32212254, 1]
        assert chart(midnight + 1, end - 1)["series"]["data"] == []
        assert client.get(DAILY, params={"startTime": 0, "endTime": DAY_MS * MAX_DAYS}).json()["code"] != 0
        for video, size, label in [("red", 1, "1 B"), ("missing", 0, "0")]:
            assert client.get(VIDEO, params={"videoId": video}).json()["data"] == {
                "videoId": video, "trafficConsumeInBytes": size, "trafficConsumeString": label}


def test_dst_transition_and_dense_day(isolated_database):
    # US spring-forward day. UTC midnight still separates the two groups.
    midnight = datetime(2026, 3, 9, tzinfo=UTC)
    last_ms = midnight - timedelta(milliseconds=1)
    collection = isolated_database.fileAccessLog
    collection.insert_many([{"size": 1, "createTime": last_ms} for _ in range(10_000)])
    collection.insert_one({"size": -7, "createTime": midnight})
    end = int(midnight.timestamp()) * 1000
    with TestClient(create_user_asgi(backend(lambda: isolated_database, traffic_statistics=True))) as client:
        for page, day, size in [(0, "2026-03-08", 10000), (1, "2026-03-09", -7)]:
            result = client.get(DAILY, params={"startTime": end - 1, "endTime": end,
                                               "page": page, "pageSize": 1}).json()["data"]
            assert result["xAxis"]["data"] == [day]
            assert result["series"]["data"] == [size]
            assert result["yAxis"]["data"] == ["9.77 KB" if page == 0 else "0"]
