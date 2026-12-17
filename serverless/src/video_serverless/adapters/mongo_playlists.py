"""Legacy playlist and playItem collections. Item mutations share one Mongo transaction."""

from datetime import UTC, datetime

from bson import ObjectId
from pymongo import ReturnDocument

from video_serverless.adapters.mongo_video_status import _id as key
from video_serverless.business.playlist_positions import instant, removal, swap_positions
from video_serverless.user_application import UserRequestError

_PACKAGE = "com.github.makewheels.video2022.playlist."


def row(doc, show=True):
    result = {field: doc.get(field) for field in ("title", "description", "ownerId", "visibility", "deleted")}
    result["id"] = str(doc["_id"])
    for field in ("createTime", "updateTime"):
        result[field] = instant(doc[field]).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    refs = doc.get("videoList") if show else None
    result["videoList"] = None if refs is None else [
        {field: ref.get(field) for field in ("playItemId", "videoId")} for ref in refs]
    return result


class MongoPlaylists:
    def __init__(self, database_provider, display_timezone):
        self.database = database_provider
        self.display_timezone = display_timezone

    def create(self, owner, request):
        now = datetime.now(UTC)
        doc = {"_id": ObjectId(), "visibility": "PUBLIC", "deleted": False,
               "createTime": now, "updateTime": now, "_class": _PACKAGE + "list.bean.Playlist"}
        if owner is not None:
            doc["ownerId"] = owner
        for field in ("title", "description"):
            if request.get(field) is not None:
                doc[field] = request[field]
        self.database().playlist.insert_one(doc)
        return row(doc)

    def get(self, playlist_id, session=None, *, include_deleted=False):
        doc = self.database().playlist.find_one({"_id": key(playlist_id)}, session=session)
        if doc is None:
            raise UserRequestError(51, "播放列表不存在", f"播放列表不存在, playlistId = {playlist_id}")
        if doc.get("deleted") and not include_deleted:
            raise UserRequestError(52, "播放列表已删除", f"播放列表已删除, playlistId = {playlist_id}")
        return doc

    def by_id(self, playlist_id, show):
        return row(self.get(playlist_id), show)

    def page(self, owner, skip, limit):
        cursor = self.database().playlist.find({"ownerId": owner, "deleted": False}).skip(max(0, skip)).limit(
            max(0, limit))
        return [row(doc) for doc in sorted(cursor, key=lambda doc: doc["updateTime"], reverse=True)]

    def related(self, owner, video_id):
        docs = self.database().playItem.find({"owner": owner, "videoId": video_id}, {"playlistId": 1})
        return list(dict.fromkeys(doc["playlistId"] for doc in docs))

    def details(self, playlist_id):
        refs = self.get(playlist_id)["videoList"]
        videos = {str(doc["_id"]): doc for doc in self.database().video.find(
            {"_id": {"$in": [key(ref["videoId"]) for ref in refs]}})}
        result = []
        for ref in refs:
            video = videos[ref["videoId"]]
            item = dict.fromkeys(("duration", "coverUrl", "watchCount", "watchId", "watchUrl", "shortUrl"))
            item["title"] = video.get("title")
            item.update(playItemId=ref["playItemId"], videoId=ref["videoId"],
                        videoStatus=video.get("status", "CREATED"))
            for source, target in (("createTime", "videoCreateTime"), ("updateTime", "videoUpdateTime")):
                value = video.get(source, datetime.now(UTC))
                item[target] = (None if value is None else
                                instant(value).astimezone(self.display_timezone).date().isoformat())
            result.append(item)
        return result

    def mutate(self, action, owner, request, *, reject_duplicates=False):
        db = self.database()
        playlist_id = request.get("playlistId")

        def change(session):
            recovering = action == "recoverPlaylist"
            # Recovery checks the user first, even when the playlist is missing.
            if recovering:
                self._check_user(db, owner, session)
            doc = self.get(playlist_id, session, include_deleted=recovering)
            if not recovering:
                self._check_user(db, owner, session)
            if doc.get("ownerId") != owner:
                raise UserRequestError(53, "播放列表和用户不匹配",
                                       f"playlist不属于user, playlistId = {playlist_id}, "
                                       f"ownerId = {doc.get('ownerId')}, userId = {owner}")
            if action in {"deletePlaylist", "recoverPlaylist"}:
                if recovering and not doc.get("deleted"):
                    raise UserRequestError(1, "未知错误", f"播放列表状态正常, 不能恢复, playlistId = {playlist_id}")
                db.playlist.update_one({"_id": doc["_id"]}, {"$set": {"deleted": not recovering}}, session=session)
                return None
            refs = doc.get("videoList") or []
            now = datetime.now(UTC)
            if action == "updatePlaylist":
                visibility = request.get("visibility", doc.get("visibility"))
                if visibility not in {"PUBLIC", "PRIVATE", "UNLISTED"}:
                    raise ValueError("Invalid visibility")
                updates = {"updateTime": now}
                update = {"$set": updates}
                if "visibility" in request:
                    updates["visibility"] = visibility
                for field in ("title", "description"):
                    if request.get(field) is None:
                        update.setdefault("$unset", {})[field] = ""
                    else:
                        updates[field] = request[field]
            else:
                video_ids = [request["videoId"]] if action == "movePlaylistItem" else request.get("videoIdList", [])
                present = {ref["videoId"] for ref in refs}
                for video_id in video_ids:
                    if db.video.find_one({"_id": key(video_id)}, {"_id": 1}, session=session) is None:
                        raise UserRequestError(22, "视频不存在", f"视频不存在, videoId = {video_id}")
                    if action == "addPlaylistItem" and reject_duplicates and video_id in present:
                        raise UserRequestError(
                            1, "未知错误", f"视频已经在播放列表里, videoId = {video_id}, playlistId = {playlist_id}")
                    if action != "addPlaylistItem" and video_id not in present:
                        raise ValueError("Video is absent from playlist")
                if action == "addPlaylistItem":
                    update = self._add(db, doc, request, present, now, session)
                elif action == "movePlaylistItem":
                    source, target = swap_positions(refs, request)
                    update = {"$set": {f"videoList.{source}": refs[target], f"videoList.{target}": refs[source],
                                       "updateTime": now}}
                else:
                    update = self._remove(db, refs, request, now, session)
            if update:
                doc = db.playlist.find_one_and_update({"_id": doc["_id"]}, update, session=session,
                                                      return_document=ReturnDocument.AFTER)
            return row(doc) if action in {"addPlaylistItem", "updatePlaylist"} else None

        with db.client.start_session() as session:
            return session.with_transaction(change)

    @staticmethod
    def _check_user(db, owner, session):
        if owner is None or db.user.find_one({"_id": key(owner)}, {"_id": 1}, session=session) is None:
            raise UserRequestError(14, "用户不存在", f"用户不存在, userId = {owner or 'null'}")

    @staticmethod
    def _add(db, doc, request, present, now, session):
        mode = request.get("addMode")
        if mode not in {"ADD_TO_TOP", "ADD_TO_BOTTOM"}:
            raise ValueError("Invalid addMode")
        refs = []
        for video_id in dict.fromkeys(request["videoIdList"]):
            if video_id in present:
                continue
            item = {"_id": ObjectId(), "playlistId": str(doc["_id"]), "videoId": video_id, "owner": doc["ownerId"],
                    "isDelete": False, "createTime": now, "updateTime": now, "_class": _PACKAGE + "item.PlayItem"}
            db.playItem.insert_one(item, session=session)
            refs.append({"playItemId": str(item["_id"]), "videoId": video_id})
        if not refs:
            return None
        push = {"$each": refs}
        if mode == "ADD_TO_TOP":
            refs.reverse()
            push["$position"] = 0
        if doc.get("videoList") is None:
            return {"$set": {"videoList": refs, "updateTime": now}}
        return {"$push": {"videoList": push}, "$set": {"updateTime": now}}

    @staticmethod
    def _remove(db, refs, request, now, session):
        ids = [key(ref["playItemId"]) for ref in refs]
        by_id = {item["_id"]: item for item in db.playItem.find({"_id": {"$in": ids}}, session=session)}
        items = [by_id[i] for i in dict.fromkeys(ids) if i in by_id]
        selected = [item["_id"] for item in removal(items, request)]
        db.playItem.update_many({"_id": {"$in": selected}}, {"$set": {"isDelete": True, "updateTime": now}},
                                session=session)
        return {"$pull": {"videoList": {"playItemId": {"$in": list(map(str, selected))}}}} if selected else None
