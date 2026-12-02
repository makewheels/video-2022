"""Generate daily OSS access bills from persisted fees."""

from collections.abc import Sequence
from datetime import datetime, timedelta, tzinfo
from datetime import time as day_time
from decimal import ROUND_HALF_DOWN, Context, Decimal, localcontext

from video_serverless.ports.daily_bills import DailyBillStore


def billing_period(profile: str, now: datetime, billing_timezone: tzinfo) -> tuple[datetime, datetime]:
    if now.utcoffset() is None:
        raise ValueError("now must include a timezone offset")
    day = now.astimezone(billing_timezone).date()
    if profile != "dev":
        day -= timedelta(days=1)
    return (
        datetime.combine(day, day_time.min, billing_timezone),
        datetime.combine(day + timedelta(days=1), day_time.min, billing_timezone),
    )


def _bill_amounts(prices: Sequence[Decimal]) -> dict[str, Decimal]:
    # Preserve all input digits through addition, including carry and scale-20 output.
    places = max(20, max(-p.as_tuple().exponent for p in prices))
    digits = max(1, max(p.adjusted() + 1 for p in prices))
    with localcontext(Context(prec=digits + places + len(str(len(prices))) + 1, rounding=ROUND_HALF_DOWN)):
        origin = abs(sum(prices, Decimal(0)).quantize(Decimal("1e-20")))
        cent = Decimal("0.01")
        difference = abs(origin.quantize(cent) - origin)
        return {
            "originChargePrice": origin,
            "roundDownPrice": difference,
            "realChargePrice": (origin - difference).quantize(cent),
        }


def generate_daily_bills(
    store: DailyBillStore, profile: str, now: datetime, billing_timezone: tzinfo
) -> list[dict]:
    start, end = billing_period(profile, now, billing_timezone)
    generated = []
    for user_id in store.user_ids():
        fees = store.created_access_fees(user_id, start, end)
        if not fees:
            continue
        bill = {
            "userId": user_id,
            "feeType": "OSS_ACCESS",
            "feeTypeName": "OSS访问文件",
            "billStatus": "CREATED",
            "chargeTime": now,
            "feeCount": len(fees),
            **_bill_amounts(tuple(fees.values())),
        }
        stored = store.create_once(user_id, start, end, bill, tuple(fees))
        if stored is not None:
            generated.append(stored)
    return generated
