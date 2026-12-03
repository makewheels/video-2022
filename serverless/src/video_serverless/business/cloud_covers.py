"""Register an FC cover once, with its file metadata and public-read ACL."""

from video_serverless.ports.cloud_covers import CoverObjects, FcCoverRecords

FC_COVER = "ALIYUN_CLOUD_FUNCTION_COVER"
MPS_COVER = "ALIYUN_MPS_SNAPSHOT"


class InvalidCoverOutput(ValueError):
    pass


def register_fc_cover(records: FcCoverRecords, objects: CoverObjects, task, manifest, clock):
    cover_id = task["refId"]
    cover = records.get("cover", cover_id)
    if not cover or cover.get("videoId") != task["videoId"]:
        raise InvalidCoverOutput("Missing cover record")
    if cover.get("status") == "READY":
        return
    key = manifest.get("imageKey")
    if not key or key != task["payloadSnapshot"].get("imageKey"):
        raise InvalidCoverOutput("Cover key mismatch")
    stored = objects.cover_metadata(key)
    if stored is None:
        raise InvalidCoverOutput("Missing cover object")
    file_id = cover.get("fileId")
    if not file_id or records.get("file", file_id) is None:
        raise InvalidCoverOutput("Missing cover file record")

    filename = key.rsplit("/", 1)[-1]
    records.patch("file", file_id, {
        "key": key, "fileStatus": "READY", "size": stored.size, "etag": stored.etag,
        "filename": filename, "extension": filename.rpartition(".")[2] if "." in filename else "",
        "storageClass": stored.storage_class, "uploadTime": stored.upload_time,
    })
    objects.publish_cover(key)
    records.patch("file", file_id, {"acl": "public-read"})
    fields = {"status": "READY", "key": key, "finishTime": clock(), "result": manifest}
    if cover.get("accessUrl") is not None and cover.get("key"):
        fields["accessUrl"] = cover["accessUrl"].replace(cover["key"], key)
    records.mark_fc_cover_ready(cover_id, fields)
