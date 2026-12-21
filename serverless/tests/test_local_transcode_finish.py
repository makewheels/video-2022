"""Reuse synthetic LOCAL ports without running the scanner."""

from unittest.mock import Mock, call

import pytest
from test_local_scan_application import scan as scan

from video_serverless.business.local_covers import LocalCoverError
from video_serverless.business.local_output_registration import InvalidLocalOutput
from video_serverless.business.local_transcode_finish import LocalTranscodeFinish


@pytest.fixture
def case(scan):
    scan.video["uploaderId"] = "owner"
    scan.store.video_exists.return_value = scan.store.user_exists.return_value = True
    scan.store.transcode.side_effect = lambda key: scan.lanes.get(key)
    scan.objects = scan.app.registration.objects
    scan.events = Mock()
    scan.finish = LocalTranscodeFinish(scan.store, scan.app.registration, scan.app.readiness,
                                      scan.events, scan.ready).finish
    return scan


def test_only_requested_lane_and_authorized_replay(case):
    other = case.lanes["b"].copy()
    case.finish("owner", "a")
    lane = case.lanes["a"]
    assert lane["status"] == "FINISHED" and lane["finishTime"] == case.app.registration.clock.return_value
    assert lane["m3u8Content"].startswith("#EXTM3U")
    assert case.video["status"] == "TRANSCODING_PARTLY_COMPLETE"
    assert case.lanes["b"] == other
    case.store.transcode.assert_called_once_with("a")
    case.store.scan_covers.assert_not_called()
    case.objects.list_outputs.assert_called_once_with("a/")
    case.objects.read_sidecar.assert_called_once_with("a/result.json")
    assert case.store.save_file.call_args.args[0]["key"] == "a/p"
    assert [row["transcodeId"] for row in case.store.insert_segments.call_args.args[0]] == ["a"]
    calls = case.objects.mock_calls.copy()
    case.store.reset_mock()
    case.finish("owner", "a")
    assert case.store.method_calls == [call.transcode("a"), call.video_exists("v"), call.user_exists("owner"),
                                       call.video("v")]
    assert case.objects.mock_calls == calls
    case.events.publish_transcode_completed.assert_called_once_with("v", "a", "")
    case.ready.assert_not_called()


def test_last_lane(case):
    case.lanes["b"]["status"] = "FINISHED"
    case.finish("owner", "a")
    case.finish("owner", "a")
    assert case.video["status"] == "READY"
    case.ready.assert_called_once_with("v")


@pytest.mark.parametrize("reason,code", [
    ("missing", 22), ("provider", 21), ("currentProvider", 21), ("video", 22), ("user", 14), ("foreign", 23),
])
@pytest.mark.parametrize("status", ["TRANSCODING", "FINISHED"])
def test_checks_before_replay(case, reason, code, status):
    case.lanes["a"]["status"] = status
    if reason in ("provider", "currentProvider"):
        case.lanes["a"][reason] = "ALIYUN_MPS_TRANSCODE"
    case.store.video_exists.return_value = reason != "video"
    case.store.user_exists.return_value = reason != "user"
    with pytest.raises(LocalCoverError) as error:
        case.finish("other" if reason == "foreign" else "owner", "missing" if reason == "missing" else "a")
    assert error.value.code == code
    assert not case.objects.mock_calls
    case.store.save_file.assert_not_called()
    case.store.insert_segments.assert_not_called()
    assert_unfinished_effects(case)


def assert_unfinished_effects(case):
    case.store.save_transcode.assert_not_called()
    case.store.lanes.assert_not_called()
    case.store.update_status.assert_not_called()
    assert not case.events.mock_calls
    case.ready.assert_not_called()


def test_missing_segment_propagates_then_retry(case):
    case.sizes.clear()
    with pytest.raises(InvalidLocalOutput, match="分片缺失"):
        case.finish("owner", "a")
    case.store.save_file.assert_not_called()
    assert_unfinished_effects(case)
    case.sizes["a/audio.ts"] = 2
    case.finish("owner", "a")
    assert case.lanes["a"]["status"] == "FINISHED"


def test_registration_failure_after_playlist_does_not_finish(case):
    case.store.insert_segments.side_effect = OSError("write failed")
    with pytest.raises(OSError, match="write failed"):
        case.finish("owner", "a")
    case.store.save_file.assert_called_once()
    assert case.lanes["a"]["status"] == "TRANSCODING"
    assert "m3u8Content" not in case.lanes["a"]
    assert_unfinished_effects(case)


@pytest.mark.parametrize("kind", ["playlist", "segment"])
def test_foreign_output_rejected(case, kind):
    if kind == "playlist":
        case.store.file_by_key.return_value = {"videoId": "foreign"}
    else:
        case.store.segments.return_value = [{"videoId": "foreign"}]
    with pytest.raises(ValueError, match="another video"):
        case.finish("owner", "a")
    assert not case.objects.mock_calls
    assert_unfinished_effects(case)


def test_wrong_sidecar_task(case):
    sidecar = Mock()
    sidecar.integer.return_value = 1
    sidecar.text.return_value = "b"
    case.objects.read_sidecar.return_value = sidecar
    with pytest.raises(InvalidLocalOutput, match="媒体参数与任务不符"):
        case.finish("owner", "a")
    case.store.save_file.assert_not_called()
    assert_unfinished_effects(case)
