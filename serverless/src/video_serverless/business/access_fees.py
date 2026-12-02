"""Calculate one OSS access fee in yuan from a FileAccessLog row."""

from collections.abc import Mapping
from datetime import datetime, tzinfo
from decimal import ROUND_HALF_DOWN, Context, Decimal, localcontext

_SCALE = Decimal("1e-20")


def calculate_access_fee(row: Mapping[str, object], billing_timezone: tzinfo) -> dict[str, object]:
    """Use the original access instant and signed Java Long byte count."""
    size = row.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or not -(2**63) <= size < 2**63:
        raise ValueError("size must be a signed 64-bit integer")

    timestamp = row.get("createTime")
    instant = datetime.fromisoformat(timestamp) if isinstance(timestamp, str) else timestamp
    if not isinstance(instant, datetime) or instant.utcoffset() is None:
        raise ValueError("createTime must include a timezone offset")
    local = instant.astimezone(billing_timezone)
    price_per_gib = Decimal("0.25") if local.hour < 8 else Decimal("0.50")
    amount = Decimal(size)
    # Isolate both rounding steps from the caller's decimal precision.
    with localcontext(Context(prec=50, rounding=ROUND_HALF_DOWN)):
        unit_price = (price_per_gib / (1024**3)).quantize(_SCALE)
        fee_price = (unit_price * amount).quantize(_SCALE).copy_abs()

    return {
        "accessId": row.get("id"),
        "userId": row.get("userId"),
        "videoId": row.get("videoId"),
        "fileId": row.get("fileId"),
        "billTime": timestamp,
        "localDate": local.date().isoformat(),
        "unitName": "GB",
        "unitPrice": unit_price,
        "amount": amount,
        "feePrice": fee_price,
    }
