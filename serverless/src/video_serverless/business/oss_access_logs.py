"""Parse individual OSS access records without retaining the object or a batch."""

from collections.abc import Callable, Iterator
from datetime import datetime

from video_serverless.ports.oss_access_logs import LogStream

_FIELDS = (
    "remoteIp reserved1 reserved2 time requestUrl httpStatus sentBytes requestTime referer userAgent "
    "hostName requestId loggingFlag requesterAliyunId operation bucketName objectName objectSize "
    "serverCostTime errorCode requestLength userId deltaDataSize syncRequest storageClass "
    "targetStorageClass transmissionAccelerationAccessPoint accessKeyId"
).split()
_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def _fields(line: str) -> Iterator[str]:
    pos = 0
    while pos < len(line):
        char = line[pos]
        if char == " ":
            pos += 1
            continue
        if char in {'"', '['}:
            end = line.index('"' if char == '"' else ']', pos + 1)
            yield line[pos + 1:end]
            pos = end + 1
            if pos < len(line) and line[pos] != " ":
                raise ValueError("missing field separator")
        else:
            end = line.find(" ", pos)
            if end == -1:
                end = len(line)
            yield line[pos:end]
            pos = end


def _integer(value: str, bits: int) -> int:
    digits = value[1:] if value.startswith(("+", "-")) else value
    if not digits.isdecimal():
        raise ValueError("invalid integer")
    number = int(value)
    if not -(1 << (bits - 1)) <= number < (1 << (bits - 1)):
        raise ValueError("integer out of range")
    return number


def _record(raw: bytearray, digest: Callable[[bytes], str], batch_id: str, file_id: str) -> dict:
    line = raw.decode("utf-8")
    fields = _fields(line.removesuffix("\r"))
    row = {}
    for name in _FIELDS:
        row[name] = next(fields, None)
        if row[name] is None:
            raise ValueError("missing field")
    day, month, rest = row["time"].split("/", 2)
    month_number = _MONTHS.index(month.lower()) + 1
    row["time"] = datetime.strptime(f"{day}/{month_number}/{rest}", "%d/%m/%Y:%H:%M:%S %z")
    for name in ("httpStatus", "requestLength"):
        row[name] = _integer(row[name], 32)
    for name in ("sentBytes", "requestTime"):
        row[name] = _integer(row[name], 64)
    for name in ("objectSize", "serverCostTime", "deltaDataSize"):
        row[name] = 0 if row[name] == "-" else _integer(row[name], 64)
    row["loggingFlag"] = row["loggingFlag"].lower() == "true"
    return dict(row, line=line, md5=digest(bytes(raw)), programBatchId=batch_id, logFileId=file_id)


def _lines(stream: LogStream, chunk_size: int, limit: int) -> Iterator[bytearray]:
    pending = bytearray()
    dropping = False
    while chunk := stream.read(chunk_size):
        start = 0
        while start < len(chunk):
            newline = chunk.find(b"\n", start)
            end = len(chunk) if newline < 0 else newline
            if len(pending) + end - start > limit:
                pending.clear()
                dropping = True
            if not dropping:
                pending.extend(chunk[start:end])
            if newline >= 0:
                if not dropping:
                    yield pending
                pending.clear()
                dropping = False
            start = end + 1
    if pending:
        yield pending


def records(stream: LogStream, digest: Callable[[bytes], str], batch_id: str, file_id: str,
            *, chunk_size: int = 65536, max_line_bytes: int = 1024 * 1024) -> Iterator[dict]:
    """Skip malformed UTF-8, malformed records and lines exceeding the byte limit (excluding LF)."""
    if chunk_size <= 0 or max_line_bytes <= 0:
        raise ValueError("read sizes must be positive")
    for raw in _lines(stream, chunk_size, max_line_bytes):
        try:
            record = _record(raw, digest, batch_id, file_id)
        except ValueError:
            continue
        yield record
