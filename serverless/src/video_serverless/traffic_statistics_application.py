from dataclasses import dataclass

from video_serverless.business.traffic_statistics import MAX_DAYS, TrafficStatistics
from video_serverless.http import Response
from video_serverless.public_video_application import _integer
from video_serverless.request_cycle import CycleResult, RequestCycle
from video_serverless.user_application import UserBindingError, _parameter
from video_serverless.video_responses import video_result

VIDEO = "/statistics/getTrafficConsume"
DAILY = "/statistics/aggregateTrafficData"
STATISTICS_METHODS = dict.fromkeys((VIDEO, DAILY), "GET")


@dataclass(frozen=True)
class TrafficStatisticsApplication:
    statistics: TrafficStatistics
    cycle: RequestCycle

    def dispatch(self, request, body=b""):
        if request.path not in STATISTICS_METHODS:
            return CycleResult(Response.json({"message": "Statistics route not found"}, 404), "not_started")
        if request.method not in {"GET", "HEAD"}:
            return CycleResult(self.cycle.error_response(UserBindingError("Request method is not supported")),
                               "not_started")

        def handle(metadata, identity):
            if metadata.path == VIDEO:
                return video_result(self.statistics.video(_parameter(metadata, "videoId")))
            return video_result(self.statistics.chart(
                _integer(metadata, "startTime", bits=64), _integer(metadata, "endTime", bits=64),
                _integer(metadata, "page", 0), _integer(metadata, "pageSize", MAX_DAYS)))

        return self.cycle.run(request, handle)
