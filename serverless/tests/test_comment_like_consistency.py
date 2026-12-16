"""Comment toggle counter behavior under contention and write failures."""

from types import SimpleNamespace
from unittest.mock import MagicMock, call

import pytest
from bson import ObjectId
from pymongo.errors import OperationFailure
from starlette.testclient import TestClient
from test_comment_writes import NOW, USER, backend
from test_playlist_crud import mongo as mongo

from video_serverless.adapters.mongo_comment_writes import MongoCommentWrites
from video_serverless.adapters.user_asgi import create_user_asgi
from video_serverless.business.comment_writes import CommentWrites


def store_for(topology):
    db = MagicMock()
    db.client.topology_description.known_servers = [SimpleNamespace(server_type_name=topology)]
    writes = CommentWrites(store=MongoCommentWrites(database_provider=lambda: db), clock=lambda: NOW)
    return db, writes


def test_stale_standalone_cancellation_only_decrements_for_the_deleted_like():
    db, writes = store_for("Standalone")
    likes = db.comment_like
    likes.find_one.return_value = {"_id": "fixture-like"}
    likes.delete_one.side_effect = [SimpleNamespace(deleted_count=1), SimpleNamespace(deleted_count=0)]

    for _ in range(2):
        assert writes.like(user_id=USER.id, comment_id="fixture-comment").error_message is None

    assert likes.delete_one.call_count == 2
    db.get_collection.return_value.update_one.assert_called_once_with(
        {"_id": "fixture-comment"}, {"$inc": {"likeCount": -1}},
    )
    db.client.start_session.assert_not_called()


def test_transaction_retry_reads_latest_like_before_choosing_counter_delta():
    db, writes = store_for("RSPrimary")
    session = db.client.start_session.return_value.__enter__.return_value
    likes = db.comment_like
    comments = db.get_collection.return_value
    likes.find_one.side_effect = [{"_id": "fixture-like"}, None]
    likes.delete_one.return_value.deleted_count = 1
    comments.update_one.side_effect = [OperationFailure("write conflict", code=112), None]

    def retry(operation, **options):
        with pytest.raises(OperationFailure, match="write conflict"):
            operation(session)
        return operation(session)

    session.with_transaction.side_effect = retry

    assert writes.like(user_id=USER.id, comment_id="fixture-comment").error_message is None

    session.with_transaction.assert_called_once()
    query = {"commentId": "fixture-comment", "userId": USER.id}
    assert likes.find_one.call_args_list == [call(query, session=session)] * 2
    likes.delete_one.assert_called_once_with({"_id": "fixture-like"}, session=session)
    likes.insert_one.assert_called_once_with(query | {"createTime": NOW}, session=session)
    assert comments.update_one.call_args_list == [
        call({"_id": "fixture-comment"}, {"$inc": {"likeCount": delta}}, session=session)
        for delta in (-1, 1)
    ]


@pytest.mark.parametrize("initially_liked", [False, True], ids=["add", "cancel"])
def test_failed_toggle_rolls_back_row_and_counter_and_http_retry_toggles_once(mongo, monkeypatch, initially_liked):
    db = mongo.client[f"comment-like-consistency-{ObjectId()}"]
    comment_id = ObjectId()
    like = {"commentId": str(comment_id), "userId": USER.id, "createTime": NOW}
    original = MongoCommentWrites.increment_likes
    attempted_deltas = []

    def fail_after_counter_write(store, comment_id, delta):
        original(store, comment_id, delta)
        attempted_deltas.append(delta)
        raise RuntimeError("synthetic failure after like counter write")

    try:
        db.user.insert_one({"_id": USER.id, "token": "fixture-comment-token"})
        db.comment.insert_one({"_id": comment_id, "likeCount": int(initially_liked)})
        db.comment_like.create_index([("commentId", 1), ("userId", 1)], unique=True, name="comment_user_idx")
        if initially_liked:
            db.comment_like.insert_one(like)
        before = list(db.comment_like.find())
        with TestClient(create_user_asgi(backend(db))) as client:
            request = {"params": {"commentId": str(comment_id)}, "headers": {"token": "fixture-comment-token"}}
            with monkeypatch.context() as patch:
                patch.setattr(MongoCommentWrites, "increment_likes", fail_after_counter_write)
                assert client.get("/comment/like", **request).json()["code"] == 1
            assert attempted_deltas == [-1 if initially_liked else 1]
            assert list(db.comment_like.find()) == before
            assert db.comment.find_one({"_id": comment_id})["likeCount"] == int(initially_liked)

            assert client.get("/comment/like", **request).json() == {"code": 0, "message": "success", "data": None}
            assert db.comment_like.count_documents({}) == int(not initially_liked)
            assert db.comment.find_one({"_id": comment_id})["likeCount"] == int(not initially_liked)
    finally:
        mongo.client.drop_database(db.name)
