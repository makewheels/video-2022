"""Store release metadata in the collection shared with the Java service."""


class MongoAppVersions:
    def __init__(self, database_provider):
        self._database_provider = database_provider

    def latest(self, platform):
        collection = self._database_provider().get_collection("appVersion")
        return collection.find_one({"platform": platform}, sort=[("versionCode", -1)])

    def insert(self, release):
        collection = self._database_provider().get_collection("appVersion")
        document = {key: value for key, value in release.items() if value is not None}
        return str(collection.insert_one(document).inserted_id)
