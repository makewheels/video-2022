"""Optional legacy /playlist HTTP endpoints."""

from dataclasses import dataclass

from video_serverless.heartbeat_json import _date, _long
from video_serverless.http import Response
from video_serverless.playback_json import _spring_object
from video_serverless.ports.playlists import Playlists
from video_serverless.profile_json import _Object, _string
from video_serverless.public_video_application import _integer
from video_serverless.request_cycle import CycleResult, RequestCycle
from video_serverless.user_application import UserBindingError, _parameter
from video_serverless.user_responses import _payload

PROTECTED = {"/playlist/getMyPlaylistByPage", "/playlist/addPlaylistItem"}

_MESSAGES = {"createPlaylist": "playlist created", "updatePlaylist": "playlist updated",
             "addPlaylistItem": "video added to playlist", "deletePlaylistItem": "video removed from playlist",
             "movePlaylistItem": "video position moved"}
METHODS = {"/playlist/" + name: "POST" for name in _MESSAGES}
_STATE_MESSAGES = {"deletePlaylist": "playlist deleted", "recoverPlaylist": "playlist recovered"}
METHODS.update({"/playlist/" + name: "GET" for name in (
    *_STATE_MESSAGES, "getPlaylistById", "getPlaylistByPage", "getMyPlaylistByPage",
    "getPlayItemListDetail", "getPlaylistByVideoId")})


_FIELDS = {
    "createPlaylist": {"title", "description"},
    "updatePlaylist": {"playlistId", "title", "description", "visibility"},
    "addPlaylistItem": {"playlistId", "videoIdList", "addMode"},
    "deletePlaylistItem": {"playlistId", "deleteMode", "videoIdList", "playItemIdList", "singleIndex",
                           "indexList", "startIndex", "endIndex", "startTime", "endTime"},
    "movePlaylistItem": {"playlistId", "videoId", "toVideoId", "moveMode", "toIndex"},
}


def _index(value):
    result = _long(value)
    if result is not None and not -(2**31) <= result < 2**31:
        raise ValueError("Invalid index")
    return result


def decode(action, body, content_type):
    try:
        fields = {}
        for name, value in _spring_object(body, content_type):
            if name not in _FIELDS[action]:
                continue
            if name.endswith("List") and value is not None:
                if not isinstance(value, list) or isinstance(value, _Object):
                    raise ValueError
                convert = _index if name == "indexList" else _string
                value = [convert(item) for item in value]
            elif name.endswith("Time"):
                value = _date(value)
            elif name.endswith("Index"):
                value = _index(value)
            else:
                value = _string(value)
            fields[name] = value
        return fields
    except (UnicodeError, ValueError, OverflowError, RecursionError):
        raise UserBindingError("Playlist request binding failed") from None


@dataclass(frozen=True)
class PlaylistCrudApplication:
    store: Playlists
    cycle: RequestCycle

    def dispatch(self, request, body=b""):
        expected = METHODS.get(request.path)
        if expected is None:
            return CycleResult(Response.json({"message": "Playlist route not found"}, 404), "not_started")
        if request.method != expected and not (expected == "GET" and request.method == "HEAD"):
            return CycleResult(self.cycle.error_response(UserBindingError("Request method is not supported")),
                               "not_started")
        action = request.path.rsplit("/", 1)[1]

        def handle(metadata, identity):
            owner = identity.user_id
            if expected == "POST":
                fields = decode(action, body, metadata.first_header("Content-Type"))
                if action in {"createPlaylist", "updatePlaylist"} and not fields.get("title"):
                    return _payload(None, 1, "播放列表title为空")
                if action == "createPlaylist":
                    data = self.store.create(owner, fields)
                else:
                    if action == "updatePlaylist":
                        fields.setdefault("visibility", None)
                    data = self.store.mutate(action, owner, fields)
                return _payload(data, message=_MESSAGES[action])
            if action in _STATE_MESSAGES:
                self.store.mutate(action, owner, {"playlistId": _parameter(metadata, "playlistId")})
                return _payload(None, message=_STATE_MESSAGES[action])
            if action == "getPlaylistByVideoId":
                data = self.store.related(owner, _parameter(metadata, "videoId"))
            elif action in {"getMyPlaylistByPage", "getPlaylistByPage"}:
                if action == "getPlaylistByPage":
                    owner = _parameter(metadata, "userId")
                data = self.store.page(owner, _integer(metadata, "skip"), _integer(metadata, "limit"))
            elif action == "getPlayItemListDetail":
                data = self.store.details(_parameter(metadata, "playlistId"))
            else:
                value = (metadata.first_parameter("showVideoList") or "false").strip().lower()
                if value not in {"true", "on", "yes", "1", "false", "off", "no", "0"}:
                    raise UserBindingError("Invalid showVideoList")
                data = self.store.by_id(_parameter(metadata, "playlistId"), value in {"true", "on", "yes", "1"})
            return _payload(data)

        return self.cycle.run(request, handle, protected=request.path in PROTECTED)
