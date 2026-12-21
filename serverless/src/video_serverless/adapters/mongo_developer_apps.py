from datetime import UTC

from bson import ObjectId
from bson.codec_options import CodecOptions
from pymongo import ReturnDocument

from video_serverless.adapters.mongo_openapi_webhooks import list_app_configs


def _record(doc):
    return {**doc, "id": str(doc["_id"])}


class _OwnedApps:
    def __init__(self, database, name, owner_field, unique_field):
        self.database = database
        self.collection = database.get_collection(name, codec_options=CodecOptions(tz_aware=True, tzinfo=UTC))
        self.owner_field = owner_field
        self.collection.create_index(unique_field, unique=True, name=unique_field)
        self.collection.create_index(owner_field, name=owner_field)

    def insert(self, fields):
        doc = fields.copy()
        doc["_id"] = self.collection.insert_one(doc).inserted_id
        return _record(doc)

    def list_owned(self, owner):
        return [_record(doc) for doc in self.collection.find({self.owner_field: owner})]

    def _owned(self, owner, app_id):
        if owner is None:
            raise ValueError("Missing owner")
        return {self.owner_field: owner, **self._key(app_id)}

    def delete_owned(self, owner, app_id):
        if not self.collection.delete_one(self._owned(owner, app_id)).deleted_count:
            raise ValueError("Missing owned app")


class MongoLegacyApps(_OwnedApps):
    def __init__(self, database):
        super().__init__(database, "developerApp", "userId", "appId")

    def _key(self, app_id):
        return {"appId": app_id}

    def by_app_id(self, app_id):
        doc = self.collection.find_one(self._key(app_id))
        return _record(doc) if doc else None

    def update_owned(self, owner, app_id, changes):
        doc = self.collection.find_one_and_update(self._owned(owner, app_id), {"$set": changes},
                                                  return_document=ReturnDocument.AFTER)
        if doc is None:
            raise ValueError("Missing owned app")
        return _record(doc)


class MongoOAuthApps(_OwnedApps):
    def __init__(self, database):
        super().__init__(database, "oAuthApp", "developerId", "clientId")

    def _key(self, app_id):
        return {"_id": ObjectId(app_id) if ObjectId.is_valid(app_id) else app_id}

    def owned_id(self, owner, app_id):
        app = self.collection.find_one(self._owned(owner, app_id), projection={"_id": 1})
        return str(app["_id"]) if app is not None else None

    def list_webhooks(self, app_id):
        configs = self.database.get_collection("webhookConfig", codec_options=CodecOptions(tz_aware=True, tzinfo=UTC))
        return list_app_configs(configs, app_id)

    def stats(self, owner):
        ids = [str(d["_id"]) for d in self.collection.find({"developerId": owner}, {"_id": 1})]
        hooks = [str(d["_id"]) for d in self.database["webhookConfig"].find({"appId": {"$in": ids}}, {"_id": 1})]
        requests = sum(d.get("totalRequests", 0) for d in
                       self.database["rateLimitRecord"].find({"appId": {"$in": ids}}, {"totalRequests": 1}))
        deliveries = self.database["webhookDelivery"].count_documents({"webhookConfigId": {"$in": hooks}})
        return dict(appCount=len(ids), webhookCount=len(hooks), totalApiRequests=requests,
                    webhookDeliveryCount=deliveries)
