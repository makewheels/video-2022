"""Retry boundaries for the legacy comment cascade."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from bson import ObjectId
from pymongo.errors import OperationFailure
from starlette.testclient import TestClient
from test_comment_writes import CASES, NOW, USER, backend, seed, state
from test_playlist_crud import mongo as mongo

from video_serverless.adapters.mongo_comment_writes import MongoCommentWrites
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.business.comment_writes import CommentWrites


@pytest.mark.parametrize("target", ["parent", "reply"])
def test_cascade_reads_and_writes_share_one_retryable_transaction(target):
    db = MagicMock()
    db.client.topology_description.known_servers = [SimpleNamespace(server_type_name="RSPrimary")]
    session = db.client.start_session.return_value.__enter__.return_value
    session.with_transaction.side_effect = lambda operation, **options: operation(session)
    comments = db.get_collection.return_value
    parent_id = None if target == "parent" else "fixture-parent"
    comment_id = f"fixture-{target}"
    comments.find_one.return_value = {"_id": comment_id, "userId": USER.id, "videoId": "fixture-video",
                                      "parentId": parent_id}
    comments.find.return_value.__enter__.return_value = [
        {"_id": "fixture-reply", "parentId": "fixture-parent"},
    ]
    db.video.find_one.return_value = {"uploaderId": "fixture-uploader"}
    writes = CommentWrites(store=MongoCommentWrites(database_provider=lambda: db), clock=lambda: NOW)

    assert writes.delete(user_id=USER.id, comment_id=comment_id).error_message is None

    session.with_transaction.assert_called_once()
    comments.find_one.assert_called_once_with({"_id": comment_id}, session=session)
    db.video.find_one.assert_called_once_with({"_id": "fixture-video"}, {"uploaderId": 1}, session=session)
    comments.delete_one.assert_called_once_with({"_id": comment_id}, session=session)
    if parent_id is None:
        comments.find.assert_called_once_with({"parentId": comment_id}, session=session)
        comments.delete_many.assert_called_once_with({"parentId": comment_id}, session=session)
        assert db.comment_like.delete_many.call_count == 2
    else:
        comments.update_one.assert_called_once_with(
            {"_id": parent_id}, {"$inc": {"replyCount": -1}}, session=session)
        assert db.comment_like.delete_many.call_count == 1
    db.comment_like.delete_many.assert_any_call({"commentId": "fixture-reply"}, session=session)
    db.comment_like.delete_many.assert_called_with({"commentId": comment_id}, session=session)
    db.video.update_one.assert_called_once_with(
        {"_id": "fixture-video"}, {"$inc": {"commentCount": -2 if parent_id is None else -1}}, session=session)


def test_standalone_keeps_existing_delete_behavior_and_error():
    db = MagicMock()
    db.client.topology_description.known_servers = [SimpleNamespace(server_type_name="Standalone")]
    comments = db.get_collection.return_value
    comments.find_one.side_effect = [{"_id": "root", "userId": USER.id, "videoId": "video"}, None]
    db.video.find_one.return_value = {"uploaderId": USER.id}
    writes = CommentWrites(store=MongoCommentWrites(database_provider=lambda: db), clock=lambda: NOW)

    assert writes.delete(user_id=USER.id, comment_id="root").error_message is None
    assert writes.delete(user_id=USER.id, comment_id="root").error_message == "评论不存在"
    db.client.start_session.assert_not_called()
    assert comments.find_one.call_count == 2
    comments.find_one.assert_called_with({"_id": "root"})
    db.video.update_one.assert_called_once_with({"_id": "video"}, {"$inc": {"commentCount": -1}})


def test_transaction_reentry_checks_comment_again_before_writing():
    db = MagicMock()
    db.client.topology_description.known_servers = [SimpleNamespace(server_type_name="RSPrimary")]
    session = db.client.start_session.return_value.__enter__.return_value
    comments = db.get_collection.return_value
    comments.find_one.side_effect = [
        {"_id": "child", "userId": USER.id, "videoId": "video", "parentId": "root"}, None,
    ]
    db.video.find_one.return_value = {"uploaderId": USER.id}
    db.video.update_one.side_effect = OperationFailure("write conflict", code=112)

    def reenter(operation, **options):
        with pytest.raises(OperationFailure, match="write conflict"):
            operation(session)
        return operation(session)

    session.with_transaction.side_effect = reenter
    writes = CommentWrites(store=MongoCommentWrites(database_provider=lambda: db), clock=lambda: NOW)

    assert writes.delete(user_id=USER.id, comment_id="child").error_message == "评论不存在"
    assert comments.find_one.call_count == 2
    comments.update_one.assert_called_once()
    comments.delete_one.assert_called_once()
    db.video.update_one.assert_called_once()


@pytest.fixture
def replica_database(mongo):
    db = mongo.client[f"comment-delete-retry-{ObjectId()}"]
    try:
        db.user.insert_one({"_id": USER.id, "token": "fixture-comment-token"})
        seed(db, next(case for case in CASES if case["scenario"] == "cascade-likes"))
        yield db
    finally:
        mongo.client.drop_database(db.name)


@pytest.mark.parametrize("target", ["parent", "reply"])
def test_failed_cascade_rolls_back_and_http_retry_only_decrements_once(replica_database, monkeypatch, target):
    db = replica_database
    before = state(db)
    root = "fixture-parent"
    reply = db.comment.find_one({"parentId": root})["_id"]
    comment_id = root if target == "parent" else reply
    original = MongoCommentWrites.increment_video_comments

    def fail_after_counter_write(store, video_id, delta):
        original(store, video_id, delta)
        raise RuntimeError("synthetic failure after counter write")

    with TestClient(create_user_asgi(backend(db))) as client:
        request = {"params": {"commentId": comment_id}, "headers": {"token": "fixture-comment-token"}}
        with monkeypatch.context() as patch:
            patch.setattr(MongoCommentWrites, "increment_video_comments", fail_after_counter_write)
            assert client.get("/comment/delete", **request).json()["code"] == 1
        assert state(db) == before

        assert client.get("/comment/delete", **request).json()["code"] == 0
        remaining = 0 if target == "parent" else 1
        assert db.video.find_one()["commentCount"] == db.comment.count_documents({}) == remaining
        assert db.comment_like.count_documents({"commentId": reply}) == 0
        if remaining:
            assert db.comment.find_one({"_id": root})["replyCount"] == 0
            assert db.comment_like.count_documents({"commentId": root}) == 1
        else:
            assert db.comment_like.count_documents({}) == 0
        after = state(db)
        assert client.get("/comment/delete", **request).json() == {
            "code": 1, "message": "评论不存在", "data": None,
        }
        assert state(db) == after
