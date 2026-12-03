from dataclasses import dataclass

from video_serverless.business.bill_reads import MAX_PAGE_SIZE, Bills
from video_serverless.http import Response
from video_serverless.ports.bill_reads import BILL_AMOUNTS, BILL_DATES
from video_serverless.public_video_application import _integer
from video_serverless.request_cycle import RequestCycle, _unauthorized
from video_serverless.user_application import UserBindingError, _parameter
from video_serverless.video_responses import _date, video_result

BILL_LIST = "/bill/getMyBillList"
BILL_DETAIL = "/bill/getBillById"
BILL_METHODS = dict.fromkeys((BILL_LIST, BILL_DETAIL), "GET")


def _time_parameter(request, name):
    return None if request.first_parameter(name) is None else _integer(request, name, bits=64)


def _bill_response(bill):
    return {
        **bill,
        **{field: None if bill[field] is None else format(bill[field], "f") for field in BILL_AMOUNTS},
        **{field: _date(bill[field]) for field in BILL_DATES},
    }


@dataclass(frozen=True)
class BillApplication:
    bills: Bills
    cycle: RequestCycle

    def dispatch(self, request, body=b""):
        def handle(metadata, identity):
            # The protected cycle checks the token again without replacing the first identity.
            if not identity.user_id:
                return _unauthorized()
            if metadata.method not in {"GET", "HEAD"}:
                raise UserBindingError("Request method is not supported")
            if metadata.path == BILL_DETAIL:
                bill = self.bills.detail(identity.user_id, _parameter(metadata, "billId"))
                if bill is None:
                    return Response.json({"code": 404, "message": "账单不存在", "data": None}, 404)
                return video_result(_bill_response(bill))
            page = self.bills.page(
                identity.user_id, _time_parameter(metadata, "startTime"), _time_parameter(metadata, "endTime"),
                _integer(metadata, "page", 0), _integer(metadata, "pageSize", MAX_PAGE_SIZE),
            )
            return video_result({"list": [_bill_response(bill) for bill in page["list"]], "total": page["total"]})

        return self.cycle.run(request, handle, protected=True)
