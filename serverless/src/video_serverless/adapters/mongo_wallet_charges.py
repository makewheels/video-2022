"""Mongo wallet charge protocol: unique intent, atomic debit marker and idempotent finalize."""

from datetime import UTC, datetime
from decimal import Decimal

from bson import ObjectId
from bson.codec_options import CodecOptions
from bson.decimal128 import Decimal128
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

_CONSUMPTION = "CONSUMPTION"
_PENDING = "PENDING"
_PAID = "PAID"
_OPTIONS = CodecOptions(tz_aware=True, tzinfo=UTC)


def _key(identifier):
    if identifier is None:
        raise ValueError("Wallet charge entity ID must not be null")
    return ObjectId(identifier) if isinstance(identifier, str) and ObjectId.is_valid(identifier) else identifier


def _money(amount):
    if isinstance(amount, Decimal128):
        return amount.to_decimal()
    return Decimal(str(amount))


def _encode(amount):
    return Decimal128(Decimal(amount))


def _marker_path(bill_id):
    if not bill_id or "." in bill_id or "$" in bill_id or "\x00" in bill_id:
        raise ValueError("Bill ID cannot be used as a pending-charge key")
    return "pendingCharges." + bill_id


class MongoWalletCharges:
    def __init__(self, database_provider):
        self.database_provider = database_provider

    def _collection(self, name):
        return self.database_provider().get_collection(name, codec_options=_OPTIONS)

    def ensure_indexes(self):
        self._collection("transaction").create_index(
            [("sourceId", 1)], unique=True, name="consumption_source_unique",
            partialFilterExpression={"transactionType": _CONSUMPTION})
        self._collection("transaction").create_index(
            [("transactionStatus", 1)], name="transaction_status")
        self._collection("wallet").create_index(
            [("pendingCharges", 1)], sparse=True, name="pending_charges")

    def bill(self, bill_id):
        row = self._collection("bill").find_one({"_id": _key(bill_id)})
        if row is None:
            return None
        amount = row.get("realChargePrice")
        return {
            "id": str(row["_id"]),
            "userId": row.get("userId"),
            "amount": None if amount is None else _money(amount),
            "billStatus": row.get("billStatus"),
            "transactionId": row.get("transactionId"),
        }

    def wallet_for_user(self, user_id, *, create):
        rows = self._collection("wallet")
        row = rows.find_one({"userId": user_id})
        if row is None and create:
            now = datetime.now(UTC)
            row = {"_id": ObjectId(), "userId": user_id, "balance": _encode("0"),
                   "createTime": now, "updateTime": now}
            rows.insert_one(row)
        if row is None:
            return None
        return {"id": str(row["_id"]), "userId": row.get("userId"),
                "balance": _money(row.get("balance", 0))}

    def claim(self, bill, wallet_id, now):
        rows = self._collection("transaction")
        document = {
            "userId": bill["userId"], "walletId": wallet_id, "amount": _encode(bill["amount"]),
            "transactionType": _CONSUMPTION, "transactionFlow": "EXPENSE",
            "transactionStatus": _PENDING, "sourceId": bill["id"],
            "transactionTime": now, "createTime": now, "updateTime": now,
        }
        try:
            inserted = rows.insert_one(dict(document)).inserted_id
        except DuplicateKeyError:
            existing = rows.find_one({"sourceId": bill["id"], "transactionType": _CONSUMPTION})
            if existing is None:
                raise
            return self._transaction(existing), False
        return self._transaction(dict(document, _id=inserted)), True

    @staticmethod
    def _transaction(row):
        return {
            "id": str(row["_id"]), "userId": row.get("userId"), "walletId": row.get("walletId"),
            "amount": None if row.get("amount") is None else _money(row["amount"]),
            "transactionStatus": row.get("transactionStatus"), "sourceId": row.get("sourceId"),
            "balance": None if row.get("balance") is None else _money(row["balance"]),
        }

    def marker(self, wallet_id, bill_id):
        path = _marker_path(bill_id)
        row = self._collection("wallet").find_one({"_id": _key(wallet_id)}, {path: 1})
        if row is None:
            return None
        marker = (row.get("pendingCharges") or {}).get(bill_id)
        if marker is None:
            return None
        return {"amount": _money(marker["amount"]), "balanceAfter": _money(marker["balanceAfter"])}

    def debit(self, wallet_id, bill_id, amount, now):
        path = _marker_path(bill_id)
        encoded = _encode(amount)
        balance_after = {"$subtract": [{"$toDecimal": "$balance"}, encoded]}
        marker = {"amount": encoded, "balanceAfter": balance_after, "createTime": now}
        wallet = self._collection("wallet").find_one_and_update(
            {"_id": _key(wallet_id), path: {"$exists": False}},
            [{"$set": {
                "balance": balance_after,
                "pendingCharges": {"$mergeObjects": ["$pendingCharges", {bill_id: marker}]},
                "updateTime": now,
            }}],
            return_document=ReturnDocument.AFTER,
        )
        if wallet is not None:
            applied = (wallet.get("pendingCharges") or {})[bill_id]
            return {"amount": Decimal(amount), "balanceAfter": _money(applied["balanceAfter"])}
        existing = self.marker(wallet_id, bill_id)
        if existing is None:
            raise ValueError("Wallet is missing while the debit marker is absent")
        return existing

    def finalize(self, transaction, bill, marker, now):
        transactions = self._collection("transaction")
        transactions.update_one(
            {"_id": _key(transaction["id"]), "transactionStatus": _PENDING},
            {"$set": {"transactionStatus": _PAID, "balance": _encode(marker["balanceAfter"]),
                      "updateTime": now}},
        )
        self._collection("bill").update_one(
            {"_id": _key(bill["id"])},
            {"$set": {"transactionId": transaction["id"], "billStatus": "CHARGED", "updateTime": now}},
        )
        self._collection("wallet").update_one(
            {"_id": _key(transaction["walletId"])},
            {"$unset": {_marker_path(bill["id"]): ""}},
        )

    def pending(self):
        rows = self._collection("transaction").find(
            {"transactionStatus": _PENDING, "transactionType": _CONSUMPTION}).limit(500)
        return tuple(self._transaction(row) for row in rows)

    def unlinked_paid(self):
        pipeline = [
            {"$match": {"transactionStatus": _PAID, "transactionType": _CONSUMPTION}},
            {"$addFields": {"billKey": {"$convert": {
                "input": "$sourceId", "to": "objectId", "onError": "$sourceId", "onNull": None}}}},
            {"$lookup": {"from": "bill", "localField": "billKey", "foreignField": "_id", "as": "bill"}},
            {"$match": {"$expr": {"$ne": [{"$arrayElemAt": ["$bill.billStatus", 0]}, "CHARGED"]}}},
            {"$limit": 200},
        ]
        with self._collection("transaction").aggregate(pipeline) as cursor:
            return tuple(self._transaction(row) for row in cursor)

    def clear_stale_markers(self):
        cleared = 0
        wallets = self._collection("wallet").find(
            {"pendingCharges": {"$exists": True}}, {"pendingCharges": 1}).limit(200)
        for wallet in wallets:
            for bill_id in tuple((wallet.get("pendingCharges") or {}).keys()):
                transaction = self._collection("transaction").find_one(
                    {"sourceId": bill_id, "transactionType": _CONSUMPTION}, {"transactionStatus": 1})
                if transaction is not None and transaction.get("transactionStatus") == _PAID:
                    self._collection("wallet").update_one(
                        {"_id": wallet["_id"]}, {"$unset": {_marker_path(bill_id): ""}})
                    cleared += 1
        return cleared