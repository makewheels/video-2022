"""Persist an explicitly supplied startup snapshot in the Spring collection."""

from datetime import datetime


class MongoStartupJournal:
    def __init__(self, database_provider):
        self._database_provider = database_provider

    def save(self, *, created_at: datetime, host_info: dict, jvm_info: dict, os_info: dict,
             runtime_info: dict, user_info: dict) -> None:
        self._database_provider().get_collection("startupLog").insert_one({
            "createTime": created_at, "hostInfo": host_info, "jvmInfo": jvm_info,
            "osInfo": os_info, "runtimeInfo": runtime_info, "userInfo": user_info,
        })
