"""Daily OSS access bills: one bill per user/period, claimed fees and Mongo amounts."""

from datetime import UTC

from bson import ObjectId
from bson.decimal128 import Decimal128
from pymongo.errors import DuplicateKeyError


def _key(identifier):
    return ObjectId(identifier) if isinstance(identifier, str) and ObjectId.is_valid(identifier) else identifier


def _money(value):
    from decimal import Decimal

    if isinstance(value, Decimal128):
        return value.to_decimal()
    return Decimal(str(value))


def _encode(value):
    from decimal import Decimal

    return Decimal128(Decimal(value))


class MongoDailyBills:
    def __init__(self, database_provider):
        self.database_provider = database_provider

    def _collection(self, name):
        from bson.codec_options import CodecOptions

        return self.database_provider().get_collection(name, codec_options=CodecOptions(tz_aware=True, tzinfo=UTC))

    def ensure_indexes(self):
        self._collection("bill").create_index(
            [("billingKey", 1)], unique=True, name="billing_key_unique", sparse=True,
        )

    def user_ids(self):
        return tuple(self._collection("ossAccessFee").distinct("userId", {"feeStatus": "CREATED"}))

    def created_access_fees(self, user_id, start, end):
        rows = self._collection("ossAccessFee").find({
            "userId": user_id, "feeStatus": "CREATED", "billTime": {"$gte": start, "$lt": end},
        })
        return {str(row["_id"]): _money(row["feePrice"]) for row in rows}

    def create_once(self, user_id, start, end, bill, fee_ids):
        if not fee_ids:
            return None
        billing_key = f"{user_id}|{start.isoformat()}|{end.isoformat()}|{bill['feeType']}"
        now = bill["chargeTime"]
        document = {
            **bill, "billingKey": billing_key,
            "originChargePrice": _encode(bill["originChargePrice"]),
            "roundDownPrice": _encode(bill["roundDownPrice"]),
            "realChargePrice": _encode(bill["realChargePrice"]),
            "walletId": None, "transactionId": None, "createTime": now, "updateTime": now,
        }
        try:
            bill_id = self._collection("bill").insert_one(document).inserted_id
        except DuplicateKeyError:
            return None
        keys = [_key(fee_id) for fee_id in fee_ids]
        claimed = self._collection("ossAccessFee").update_many(
            {"_id": {"$in": keys}, "userId": user_id, "feeStatus": "CREATED"},
            {"$set": {"feeStatus": "CHARGED", "billId": str(bill_id), "updateTime": now}},
        )
        if claimed.modified_count != len(keys):
            # The bill is the commit point; a stale fee claim rolls the whole write back.
            self._collection("bill").delete_one({"_id": bill_id})
            self._collection("ossAccessFee").update_many(
                {"_id": {"$in": keys}, "billId": str(bill_id)},
                {"$set": {"feeStatus": "CREATED", "updateTime": now}, "$unset": {"billId": ""}},
            )
            return None
        return {**bill, "id": str(bill_id), "billingKey": billing_key}