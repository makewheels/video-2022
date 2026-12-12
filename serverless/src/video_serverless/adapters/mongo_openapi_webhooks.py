from datetime import UTC
from functools import cached_property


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

    def insert_config(self, fields):
        identifier = self._configs.insert_one(_stored(fields)).inserted_id
        return _config({**fields, "_id": identifier})

    def list_configs(self, app_id):
        return [_config(doc) for doc in self._configs.find({"appId": app_id})]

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

    def video_app_id(self, video_id):
        video = self._database_provider()["video"].find_one({"_id": _key(video_id)}, projection={"apiAppId": 1})
        return None if video is None else video.get("apiAppId")
