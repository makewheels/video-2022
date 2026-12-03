from datetime import UTC
from decimal import Decimal

from video_serverless.ports.bill_reads import BILL_AMOUNTS, BILL_FIELDS

_PROJECTION = dict.fromkeys(BILL_FIELDS, 1)


def _bill(document, decimal128):
    row = {field: document.get(field) for field in BILL_FIELDS}
    row["id"] = str(document["_id"])
    for field in BILL_AMOUNTS:
        value = row[field]
        if value is not None:
            value = value.to_decimal() if isinstance(value, decimal128) else Decimal(str(value))
            if not value.is_finite():
                raise ValueError("Stored bill amount must be finite")
            row[field] = value
    return row


def _owned(user_id):
    # Mongo equality alone would also match malformed arrays containing the caller's ID.
    return {"userId": {"$eq": user_id, "$not": {"$type": "array"}}}


class MongoBillReads:
    def __init__(self, database_provider):
        self.database_provider = database_provider

    def _collection(self):
        from bson.codec_options import CodecOptions

        return self.database_provider().get_collection("bill", codec_options=CodecOptions(tz_aware=True, tzinfo=UTC))

    def page(self, user_id, start, end, skip, limit):
        from bson.decimal128 import Decimal128

        query = _owned(user_id)
        bounds = {}
        if start is not None:
            bounds["$gte"] = start
        if end is not None:
            bounds["$lt"] = end
        if bounds:
            query["chargeTime"] = bounds
        pipeline = [
            {"$match": query},
            {"$sort": {"chargeTime": -1, "_id": -1}},
            {"$project": _PROJECTION},
            {"$facet": {"list": [{"$skip": skip}, {"$limit": limit}], "count": [{"$count": "total"}]}},
        ]
        with self._collection().aggregate(pipeline, maxTimeMS=1_000) as cursor:
            page = next(cursor)
        count = page["count"]
        return [_bill(row, Decimal128) for row in page["list"]], count[0]["total"] if count else 0

    def find(self, user_id, bill_id):
        from bson import Decimal128, ObjectId

        key = ObjectId(bill_id) if ObjectId.is_valid(bill_id) else bill_id
        row = self._collection().find_one({"_id": key, **_owned(user_id)}, _PROJECTION, max_time_ms=1_000)
        return None if row is None else _bill(row, Decimal128)
