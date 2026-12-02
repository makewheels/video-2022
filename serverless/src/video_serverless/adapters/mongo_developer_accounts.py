from datetime import UTC

from bson import ObjectId
from bson.codec_options import CodecOptions
from pymongo.errors import DuplicateKeyError

from video_serverless.ports.developer_accounts import Developer, DuplicateEmail


class MongoDeveloperAccounts:
    def __init__(self, database):
        self.collection = database.get_collection("developer", codec_options=CodecOptions(tz_aware=True, tzinfo=UTC))
        self.collection.create_index("email", unique=True, name="email")

    def _read(self, query):
        doc = self.collection.find_one(query, max_time_ms=1000)
        if doc is None:
            return None
        return Developer(str(doc["_id"]), doc.get("email"), doc.get("passwordHash"), doc.get("name"),
                         doc.get("company"), doc.get("status", "active"), doc.get("createTime"))

    def by_email(self, email):
        return self._read({"email": email})

    def by_id(self, developer_id):
        return self._read({"_id": ObjectId(developer_id) if ObjectId.is_valid(developer_id) else developer_id})

    def insert(self, developer):
        key = ObjectId(developer.id) if ObjectId.is_valid(developer.id) else developer.id
        doc = {"_id": key, "email": developer.email, "name": developer.name, "company": developer.company,
               "passwordHash": developer.password_hash, "status": developer.status,
               "createTime": developer.created, "updateTime": developer.created}
        try:
            self.collection.insert_one(doc)
        except DuplicateKeyError:
            raise DuplicateEmail() from None
