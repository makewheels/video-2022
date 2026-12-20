"""Legacy batch cover lookup, two-hour signing, with shared object URL capability."""

from bson import ObjectId


class MongoCoverUrls:
    def __init__(self, database_provider, urls, *, preview=False):
        self._preview = preview
        self._database_provider = database_provider
        self._urls = urls

    def signed_one(self, cover_id):
        if cover_id is None:
            return None
        key = ObjectId(cover_id) if ObjectId.is_valid(cover_id) else cover_id
        doc = self._database_provider().cover.find_one({"_id": key}, {"key": 1})
        if doc is None or doc.get("key") is None:
            return None
        return self._urls.sign(doc["key"], 7200)

    def signed(self, cover_ids):
        keys = [ObjectId(value) if ObjectId.is_valid(value) else value for value in cover_ids]
        options = {"projection": {"_id": 1, "key": 1}} if self._preview else {}
        documents = list(self._database_provider().get_collection("cover").find({"_id": {"$in": keys}}, **options))
        by_key = {}
        for document in documents:
            key = document.get("key")
            by_key[key] = self._urls.sign(key, 7200)
        return {str(document["_id"]): by_key[document.get("key")] for document in documents}
