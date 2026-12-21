import hashlib
import json
from datetime import UTC
from functools import cached_property

from video_serverless.ports.openapi_webhooks import DEVELOPER_DELIVERY, OPENAPI_DELIVERY


def _key(value):
    from bson import ObjectId

    return ObjectId(value) if ObjectId.is_valid(value) else value


def _config(document):
    fields = ("appId", "url", "events", "secret", "status", "createTime", "updateTime")
    return {"id": str(document["_id"]), **{field: document.get(field) for field in fields}}


def _stored(fields):
    stored = {name: value for name, value in fields.items() if value is not None}
    response = stored.get("responseBody")
    if response is not None:
        # A Java substring can split a surrogate pair. BSON strings need valid UTF-8.
        stored["responseBody"] = response.encode("utf-16-le", errors="surrogatepass").decode(
            "utf-16-le", errors="replace"
        )
    return stored


def list_app_configs(collection, app_id):
    return [_config(doc) for doc in collection.find({"appId": app_id})]


class MongoOpenAPIWebhooks:
    def __init__(self, database_provider):
        self._database_provider = database_provider

    def _collection(self, name, index):
        from bson.codec_options import CodecOptions

        options = CodecOptions(tz_aware=True, tzinfo=UTC)
        collection = self._database_provider().get_collection(name, codec_options=options)
        collection.create_index(index, name=index)
        return collection

    @cached_property
    def _configs(self):
        return self._collection("webhookConfig", "appId")

    @cached_property
    def _deliveries(self):
        return self._collection("webhookDelivery", "webhookConfigId")

    @cached_property
    def _recoverable_deliveries(self):
        from bson.codec_options import CodecOptions
        from pymongo import WriteConcern

        collection = self._database_provider().get_collection(
            "webhookDelivery", codec_options=CodecOptions(tz_aware=True, tzinfo=UTC),
            write_concern=WriteConcern(w="majority"),
        )
        collection.create_index([("deliveryKind", 1), ("status", 1), ("deadline", 1)],
                                name="webhookDeliveryDeadline")
        return collection

    def insert_config(self, fields):
        identifier = self._configs.insert_one(_stored(fields)).inserted_id
        return _config({**fields, "_id": identifier})

    def list_configs(self, app_id):
        return list_app_configs(self._configs, app_id)

    def delete_app_config(self, app_id, config_id):
        query = {"_id": _key(config_id), "appId": app_id}
        return self._database_provider()["webhookConfig"].delete_one(query).deleted_count == 1

    def delete_config(self, config_id):
        self._configs.delete_one({"_id": _key(config_id)})

    def subscriptions(self, app_id, event):
        query = {"appId": app_id, "status": "active", "events": event}
        return [_config(doc) for doc in self._configs.find(query)]

    def insert_delivery(self, fields):
        return str(self._deliveries.insert_one(_stored(fields)).inserted_id)

    def save_delivery(self, delivery_id, fields):
        key = _key(delivery_id)
        self._deliveries.replace_one({"_id": key}, {**_stored(fields), "_id": key}, upsert=True)

    def enqueue_delivery(self, fields):
        if fields["deliveryKind"] != OPENAPI_DELIVERY or fields["event"] != "video.upload.completed":
            self._recoverable_deliveries.insert_one(_stored(fields))
            return

        from bson import ObjectId

        # Replays sign a fresh timestamp. Keep the first signed payload and all recovery state.
        video_id = json.loads(fields["payload"])["data"]["videoId"]
        key = json.dumps([OPENAPI_DELIVERY, fields["event"], fields["webhookConfigId"], video_id],
                         separators=(",", ":")).encode()
        identity = ObjectId(hashlib.sha256(key).digest()[:12])
        self._recoverable_deliveries.update_one(
            {"_id": identity}, {"$setOnInsert": _stored(fields)}, upsert=True,
        )

    def due_deliveries(self, now, limit):
        return self._recoverable_deliveries.find({
            "deliveryKind": {"$in": [DEVELOPER_DELIVERY, OPENAPI_DELIVERY]},
            "status": "pending", "deadline": {"$lte": now},
        }).sort("deadline", 1).limit(limit)

    def change_delivery(self, observed, fields):
        from pymongo import ReturnDocument

        match = {name: observed[name] for name in ("_id", "deliveryKind", "status", "deadline", "attemptCount")}
        match["leased"] = observed.get("leased")
        update = {"$set": _stored(fields)}
        unset = {name: "" for name, value in fields.items() if value is None}
        if unset:
            update["$unset"] = unset
        return self._recoverable_deliveries.find_one_and_update(match, update, return_document=ReturnDocument.AFTER)

    def video_app_id(self, video_id):
        video = self._database_provider()["video"].find_one({"_id": _key(video_id)}, projection={"apiAppId": 1})
        return None if video is None else video.get("apiAppId")
