"""Position selection follows the legacy ordered PlayItem list."""

from datetime import UTC, datetime


def index(value, length):
    if type(value) is not int or not 0 <= value < length:
        raise ValueError("Invalid playlist index")
    return value


def instant(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, UTC)
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def removal(items, request):
    mode = request.get("deleteMode")
    if mode == "ALL_ITEMS":
        return items
    if mode in {"VIDEO_ID_LIST", "PLAY_ITEM_ID_LIST"}:
        field, parameter = ("videoId", "videoIdList") if mode == "VIDEO_ID_LIST" else ("_id", "playItemIdList")
        ids = set(request[parameter])
        return [item for item in items if str(item[field]) in ids]
    if mode == "SINGLE_INDEX":
        return [items[index(request["singleIndex"], len(items))]]
    if mode == "INDEX_LIST":
        return [items[index(i, len(items))] for i in request["indexList"]]
    if mode == "INDEX_RANGE":
        start = index(request["startIndex"], len(items) + 1)
        end = index(request["endIndex"], len(items) + 1)
        if start > end:
            raise ValueError("Invalid playlist range")
        return items[start:end]
    if mode in {"TIME_RANGE", "UPDATE_TIME_RANGE"}:
        field = "createTime" if mode == "TIME_RANGE" else "updateTime"
        start, end = instant(request["startTime"]), instant(request["endTime"])
        return [item for item in items if start <= instant(item[field]) <= end]
    raise ValueError("Invalid deleteMode")


def swap_positions(refs, request):
    videos = [ref["videoId"] for ref in refs]
    source = videos.index(request["videoId"])
    mode = request.get("moveMode")
    if mode == "TO_INDEX":
        target = index(request["toIndex"], len(refs))
    elif mode in {"BEFORE_VIDEO", "AFTER_VIDEO"}:
        target = videos.index(request["toVideoId"])
    elif mode == "TO_TOP":
        target = 0
    elif mode == "TO_BOTTOM":
        target = len(refs) - 1
    else:
        raise ValueError("Invalid moveMode")
    return source, target
