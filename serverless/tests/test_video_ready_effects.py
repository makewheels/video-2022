import pytest

from video_serverless.business.openapi_webhooks import WebhookEventPublisher
from video_serverless.business.video_ready_effects import VideoReadyEffects


class Fake:
    def __init__(self):
        self.record = {"_id": "v", "status": "READY", "uploaderId": "u",
                       "link": {"hasLink": False}, "rawFileId": "f"}
        self.raw = {"_id": "f", "key": "raw/source", "storageClass": "Standard"}
        self.calls = []
        self.failure = None
        self.ready = VideoReadyEffects(self, self.change, WebhookEventPublisher(lambda _: "app", self))

    def video(self, video_id):
        assert video_id == "v"
        return self.record

    def file(self, file_id):
        assert file_id == "f"
        self.calls.append(("file", file_id))
        return self.raw.copy() if self.raw is not None else None

    def change(self, key, storage_class):
        self.calls.append(("change", key, storage_class))
        if self.failure == "change":
            raise RuntimeError("change")

    def save_file(self, document):
        self.calls.append(("save", document))
        if self.failure == "save":
            return False
        self.raw = document.copy()
        return True

    def dispatch(self, app_id, event, data):
        self.calls.append((app_id, event, data))
        if self.failure == "publish":
            raise RuntimeError("publish")


EVENT = ("app", "video.upload.completed", {"videoId": "v", "userId": "u"})
STEPS = [("file", "f"), ("change", "raw/source", "IA"),
         ("save", {"_id": "f", "key": "raw/source", "storageClass": "IA"}), EVENT]


@pytest.mark.parametrize("storage_class", ["Standard", "ia", " IA ", None])
def test_original_changes_object_then_saves_then_publishes(storage_class):
    fake = Fake()
    fake.raw["storageClass"] = storage_class
    fake.ready("v")
    assert fake.calls == STEPS


def test_already_ia_only_reads_and_publishes():
    fake = Fake()
    fake.raw["storageClass"] = "IA"
    fake.ready("v")
    assert fake.calls == [("file", "f"), EVENT]


def test_link_needs_no_raw_file():
    fake = Fake()
    fake.record.pop("rawFileId")
    fake.record["link"] = {"hasLink": True}
    fake.ready("v")
    assert fake.calls == [EVENT]


@pytest.mark.parametrize("failure,count", [("change", 2), ("save", 3), ("publish", 4)])
def test_failure_propagates_and_replay_resumes_from_saved_file(failure, count):
    fake = Fake()
    fake.failure = failure
    with pytest.raises(RuntimeError):
        fake.ready("v")
    assert fake.calls == STEPS[:count]
    assert fake.raw["storageClass"] == ("IA" if failure == "publish" else "Standard")

    fake.failure = None
    fake.ready("v")
    replay = [("file", "f"), EVENT] if failure == "publish" else STEPS
    assert fake.calls == STEPS[:count] + replay


@pytest.mark.parametrize("video_id", [None, " ", 1])
def test_invalid_id_before_lookup(video_id):
    with pytest.raises(ValueError):
        Fake().ready(video_id)


@pytest.mark.parametrize("patch", [
    None, {"_id": "other"}, {"status": "TRANSCODING"}, {"status": None},
    {"link": None}, {"link": {}}, {"link": {"hasLink": 0}}, {"link": {"hasLink": "false"}},
    {"uploaderId": " "}, {"uploaderId": None, "link": {"hasLink": True}},
    {"rawFileId": ""}, {"rawFileId": None},
])
def test_invalid_video_has_no_effects(patch):
    fake = Fake()
    fake.record = None if patch is None else fake.record | patch
    with pytest.raises(ValueError):
        fake.ready("v")
    assert fake.calls == []


@pytest.mark.parametrize("raw", [
    None, {"_id": "f", "key": "raw", "deleted": True},
    {"_id": "f", "key": "raw", "hasLink": True},
    {"_id": "f", "key": "raw", "fileType": "COVER"},
    {"_id": "f"}, {"_id": "other", "key": "raw"}, {"_id": "f", "key": " "},
    {"_id": "f", "key": 123}, {"_id": "f", "key": "raw", "videoId": "other"},
])
@pytest.mark.parametrize("storage_class", ["Standard", "IA"])
def test_invalid_file_has_no_effects(raw, storage_class):
    fake = Fake()
    fake.raw = None if raw is None else raw | {"storageClass": storage_class}
    with pytest.raises(ValueError):
        fake.ready("v")
    assert fake.calls == [("file", "f")]


@pytest.mark.parametrize("field", ["_id", "status", "link", "uploaderId", "rawFileId"])
def test_missing_video_field_has_no_effects(field):
    fake = Fake()
    del fake.record[field]
    with pytest.raises(ValueError):
        fake.ready("v")
    assert fake.calls == []
