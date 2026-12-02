import hashlib
from datetime import datetime
from io import BytesIO
from types import SimpleNamespace

import pytest

from video_serverless.adapters.oss_access_logs import OssAccessLogs

LINE = (' 192.0.2.1 - - [07/Jun/2023:07:16:10 +0800] "GET /路径 HTTP/1.1" 200 4294967296 32 "-" '
        '"agent one" "different.host" "req" "TRUE" "requester" "GetObject" "video" "路径" - 17 '
        '"-" 926 "owner" - "-" "standard" "-" "-" "example-id"')


class Object(BytesIO):
    def __init__(self, data, size):
        super().__init__(data)
        self.size = size
        self.resp = SimpleNamespace(response=self)

    def read(self, size):
        assert size == self.size
        return super().read(size)


class Bucket:
    def __init__(self, stream):
        self.stream = stream

    def get_object(self, key):
        assert key == "logs/data"
        return self.stream


def opened(stream, **kwargs):
    return OssAccessLogs(Bucket(stream)).open("logs/data", "batch", "file", chunk_size=stream.size, **kwargs)


def test_all_fields_utf8_split_across_reads_and_unterminated_final_line():
    line = LINE + ' "later field"'
    stream = Object(line.encode(), 1)
    with opened(stream) as rows:
        assert list(rows) == [dict(
            programBatchId="batch", logFileId="file", line=line,
            md5=hashlib.md5(line.encode(), usedforsecurity=False).hexdigest(),
            remoteIp="192.0.2.1", reserved1="-", reserved2="-",
            time=datetime.fromisoformat("2023-06-07T07:16:10+08:00"), requestUrl="GET /路径 HTTP/1.1",
            httpStatus=200, sentBytes=4294967296, requestTime=32, referer="-", userAgent="agent one",
            hostName="different.host", requestId="req", loggingFlag=True, requesterAliyunId="requester",
            operation="GetObject", bucketName="video", objectName="路径", objectSize=0, serverCostTime=17,
            errorCode="-", requestLength=926, userId="owner", deltaDataSize=0, syncRequest="-",
            storageClass="standard", targetStorageClass="-", transmissionAccelerationAccessPoint="-",
            accessKeyId="example-id",
        )]
    assert stream.closed


@pytest.mark.parametrize("bad", [
    b"too few", LINE.replace("Jun", "Foo").encode(), LINE.replace("200", "2147483648").encode(),
    LINE.replace("4294967296", "-").encode(), LINE.replace("32", "1_0").encode(),
    LINE.replace("owner", "BAD").encode().replace(b"BAD", b"\xff"), LINE[:-1].encode(),
])
def test_bad_row_skipped_then_crlf_row(bad):
    stream = Object(bad + b"\n" + LINE.encode() + b"\r\n", 17)
    with opened(stream) as rows:
        assert [row["line"] for row in rows] == [LINE + "\r"]
    assert stream.closed


def test_over_limit_discards_through_newline_and_resumes_at_limit():
    valid = LINE.encode()
    stream = Object(b"x" * 100000 + valid + b"\n" + valid + b"\n" + valid + b"x", 31)
    with opened(stream, max_line_bytes=len(valid)) as rows:
        assert [row["line"] for row in rows] == [LINE]


def test_empty_object():
    stream = Object(b"", 16)
    with opened(stream) as rows:
        assert list(rows) == []
    assert stream.closed


def test_close_after_first_row_without_reading_rest():
    stream = Object((LINE.encode() + b"\n") * 100, 64)
    with opened(stream) as rows:
        assert next(rows)["userId"] == "owner"
        assert stream.tell() < len(LINE.encode()) + 65
    assert stream.closed


def test_close_on_read_failure():
    class Broken(Object):
        def read(self, size):
            raise OSError("read failed")

    stream = Broken(b"", 64)
    with pytest.raises(OSError), opened(stream) as rows:
        next(rows)
    assert stream.closed
