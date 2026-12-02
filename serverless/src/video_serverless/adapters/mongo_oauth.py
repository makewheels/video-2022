from datetime import UTC

from bson import ObjectId
from bson.codec_options import CodecOptions
from pymongo import ReturnDocument


class MongoOAuthStore:
    def __init__(self, database):
        self.apps = database["oAuthApp"]
        self.tokens = database.get_collection("oAuthToken", codec_options=CodecOptions(tz_aware=True, tzinfo=UTC))
        self.tokens.create_index("accessToken", unique=True, name="accessToken")
        self.tokens.create_index("appId", name="appId")

    def client(self, client_id):
        return self.apps.find_one({"clientId": client_id})

    def insert(self, token):
        self.tokens.insert_one(token)

    def rotate(self, refresh_token, changes):
        return self.tokens.find_one_and_update({"refreshToken": refresh_token}, {"$set": changes},
                                              return_document=ReturnDocument.AFTER)

    def by_access(self, access_token):
        return self.tokens.find_one({"accessToken": access_token})

    def revoke(self, access_token):
        self.tokens.delete_one({"accessToken": access_token})

    def app_by_id(self, app_id):
        return self.apps.find_one({"_id": ObjectId(app_id) if ObjectId.is_valid(app_id) else app_id})
