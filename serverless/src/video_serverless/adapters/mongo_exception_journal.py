"""Read and write the existing Spring exceptionLog collection."""

import re
from datetime import UTC

from bson import ObjectId
from bson.codec_options import CodecOptions

from video_serverless.ports.exception_journal import ExceptionEntry, ExceptionLog


class MongoExceptionJournal:
    def __init__(self, database_provider, clock):
        self._database_provider = database_provider
        self._clock = clock

    def save(self, entry: ExceptionEntry) -> None:
        document = {"createTime": entry.created_at, "exceptionStackTrace": entry.stack_trace}
        if entry.exception_message is not None:
            document["exceptionMessage"] = entry.exception_message
        if entry.system_error_code is not None:
            document["systemErrorCode"] = entry.system_error_code
        if entry.system_error_message is not None:
            document["systemErrorMessage"] = entry.system_error_message
        self._database_provider().get_collection("exceptionLog").insert_one(document)

    def find_by_id(self, identifier: str) -> ExceptionLog | None:
        # Spring maps a hexadecimal String ID to ObjectId without falling back to a BSON string.
        key = ObjectId(identifier) if re.fullmatch(r"[0-9a-fA-F]{24}", identifier) else identifier
        collection = self._database_provider().get_collection(
            "exceptionLog", codec_options=CodecOptions(tz_aware=True, tzinfo=UTC))
        row = collection.find_one({"_id": key})
        if row is None:
            return None
        return {
            "id": str(row["_id"]),
            "systemErrorCode": row.get("systemErrorCode"),
            "systemErrorMessage": row.get("systemErrorMessage"),
            "exceptionMessage": row.get("exceptionMessage"),
            "exceptionStackTrace": row.get("exceptionStackTrace"),
            # The Java constructor initializes an absent date. An explicit null overwrites it.
            "createTime": row["createTime"] if "createTime" in row else self._clock(),
        }
