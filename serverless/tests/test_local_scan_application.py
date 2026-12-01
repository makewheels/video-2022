from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from video_serverless.business.local_output_registration import LocalOutputRegistration
from video_serverless.business.video_readiness import VideoReadiness
from video_serverless.local_scan_application import LocalScanApplication
from video_serverless.ports.local_output_registration import StoredOutput
from video_serverless.ports.video_readiness import LaneState


@pytest.fixture
def scan():
    video = dict(_id="v", transcodeMode="LOCAL", transcodeIds=["a", "b"], status="PREPARE_TRANSCODING", rawFileId="f")
    lanes = {i: dict(_id=i, m3u8Key=i + "/p", videoId="v", provider="LOCAL_TRANSCODE", status="TRANSCODING")
             for i in video["transcodeIds"]}
    objects = Mock()
    sizes = {"a/audio.ts": 2, "b/video.m4s": 3}
    objects.read_sidecar.return_value = None
    playlists = {"a/p": "#EXTM3U\n#EXTINF:1,\naudio.ts\n#EXT-X-ENDLIST",
                 "b/p": '#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n#EXTINF:1,\nvideo.m4s\n#EXT-X-ENDLIST'}
    objects.read_text.side_effect = objects.signed_playlist.side_effect = playlists.get
    objects.size.side_effect = objects.cover_size.side_effect = sizes.get

    def metadata(key):
        return StoredOutput(key, sizes.get(key, 1), None, None, None)

    objects.metadata.side_effect = metadata
    objects.list_outputs.side_effect = lambda prefix: [metadata(k) for k in sizes if k.startswith(prefix)]
    store = Mock()
    store.video.side_effect = lambda _: video.copy()
    store.transcode.side_effect = lambda i: lanes[i].copy()
    store.save_transcode.side_effect = lambda row: lanes.update({row["_id"]: row.copy()})
    store.file_by_key.return_value = store.segment.return_value = None
    store.segments.return_value = []
    store.scan_covers.return_value = []
    store.file.return_value = {"videoId": "v"}
    store.lanes.side_effect = lambda ids: [LaneState("LOCAL_TRANSCODE", None, lanes[i]["status"]) for i in ids]
    store.update_status.side_effect = lambda _, status: video.update(status=status)
    ready = Mock()
    app = LocalScanApplication(LocalOutputRegistration(store, objects, Mock(), Mock(), Mock()), VideoReadiness(store),
                               ready)
    return SimpleNamespace(app=app, sizes=sizes, store=store, video=video, lanes=lanes, ready=ready)


def test_partial_then_init_then_duplicate(scan):
    result = scan.app.scan("v", "f")
    assert result == {"status": "TRANSCODING_PARTLY_COMPLETE", "pending": {"b": "init segment 缺失: init.mp4"}}
    scan.ready.assert_not_called()
    scan.sizes["b/init.mp4"] = 1
    assert scan.app.scan("v") == {"status": "READY", "pending": {}}
    assert scan.app.scan("v") == {"status": "READY", "pending": {}}
    assert scan.store.insert_segments.call_count == 2
    assert scan.store.save_transcode.call_count == 4
    scan.ready.assert_called_once_with("v")


def test_ready_does_not_regress(scan):
    scan.video["status"] = "READY"
    assert scan.app.scan("v")["status"] == "READY"
    scan.store.update_status.assert_not_called()
    scan.ready.assert_not_called()


@pytest.mark.parametrize("foreign", ["source", "lane", "playlist", "segment"])
def test_foreign_references(scan, foreign):
    if foreign == "source":
        scan.store.file.return_value = {"videoId": "other"}
    elif foreign == "lane":
        scan.lanes["b"]["videoId"] = "other"
    elif foreign == "playlist":
        scan.store.file_by_key.return_value = {"videoId": "other"}
    else:
        scan.store.segments.return_value = [{"videoId": "other"}]
    with pytest.raises(ValueError):
        scan.app.scan("v", "f")
    scan.store.save_transcode.assert_not_called()


def test_cover_revisited_after_upload(scan):
    cover = {"_id": "c", "fileId": "cf", "key": "cover.jpg"}
    scan.store.scan_covers.return_value = [cover]
    scan.store.file.return_value = {"videoId": "v", "key": "cover.jpg"}
    assert "c" in scan.app.scan("v")["pending"]
    scan.store.attach_scanned_cover.assert_not_called()
    scan.sizes["cover.jpg"] = 8
    assert "c" not in scan.app.scan("v")["pending"]
    scan.store.attach_scanned_cover.assert_called_once_with("v", "c")


def test_missing_media_segment_does_not_finish_lane(scan):
    del scan.sizes["a/audio.ts"]
    assert scan.app.scan("v")["pending"]["a"] == "分片缺失: audio.ts"
    scan.store.insert_segments.assert_not_called()
    scan.ready.assert_not_called()


def test_foreign_cover_file(scan):
    scan.store.scan_covers.return_value = [{"_id": "c", "fileId": "cf", "key": "c.jpg"}]
    scan.store.file.return_value = {"videoId": "other", "key": "c.jpg"}
    with pytest.raises(ValueError, match="Cover file"):
        scan.app.scan("v")
    scan.store.finish_scanned_cover.assert_not_called()


def test_concurrent_ready_transition_only_winner_calls_back(scan):
    from video_serverless.ports.video_readiness import ConcurrentStatusChange

    scan.sizes["b/init.mp4"] = 1
    scan.store.update_status.side_effect = ConcurrentStatusChange("READY")
    assert scan.app.scan("v")["status"] == "READY"
    scan.ready.assert_not_called()
