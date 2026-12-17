"""只读取证在 HTTP 收包和解码阶段共用的响应大小边界。"""

from collections.abc import Iterator

import httpx2

from opsswarm.investigation.errors import InvestigationDataSourceFailure


class _BodyTooLarge(Exception):
    pass


class _InvalidLength(ValueError):
    pass


class _BoundedWireStream(httpx2.SyncByteStream):
    def __init__(self, stream: httpx2.SyncByteStream, limit: int, declared: int | None) -> None:
        self._stream = stream
        self._limit = limit
        self._declared = declared

    def __iter__(self) -> Iterator[bytes]:
        size = 0
        for chunk in self._stream:
            size += len(chunk)
            if size > self._limit:
                raise _BodyTooLarge
            if self._declared is not None and size > self._declared:
                raise _InvalidLength
            yield chunk
        if self._declared is not None and size != self._declared:
            raise _InvalidLength

    def close(self) -> None:
        self._stream.close()


def read_evidence_body(
    response: httpx2.Response, *, limit: int, source_code: str, source_label: str
) -> bytes:
    """在调用方持有响应上下文时，完整读取有界正文或报告来源失败。"""

    try:
        return _read_body(response, limit)
    except _BodyTooLarge as error:
        raise InvestigationDataSourceFailure(
            error_code=f"{source_code}_response_too_large",
            message=f"{source_label}响应超过允许大小",
        ) from error
    except (_InvalidLength, httpx2.DecodingError) as error:
        raise InvestigationDataSourceFailure(
            error_code=f"{source_code}_invalid_response",
            message=f"{source_label}响应的传输格式无效",
            http_status=response.status_code,
        ) from error


def _read_body(response: httpx2.Response, limit: int) -> bytes:
    encodings = response.headers.get_list("content-encoding", split_commas=True)
    # 压缩后的封装可能略大于原文，允许传输余量，解码结果仍受原上限约束。
    encoded = any(value.strip().lower() != "identity" for value in encodings)
    wire_limit = 2 * limit if encoded else limit
    length = response.headers.get("content-length")
    declared = None
    if length is not None:
        if not length.isascii() or not length.isdecimal():
            raise _InvalidLength
        try:
            declared = int(length)
        except ValueError as error:
            raise _InvalidLength from error
        if declared > wire_limit:
            raise _BodyTooLarge

    if response.is_stream_consumed:
        # 已物化的压缩响应可能缺少原始传输量，此时仍检查头部和解码后的正文。
        payload = response.content
        wire_size = (response.num_bytes_downloaded or None) if encoded else len(payload)
        if len(payload) > limit or (wire_size is not None and wire_size > wire_limit):
            raise _BodyTooLarge
        if declared is not None and wire_size is not None and wire_size != declared:
            raise _InvalidLength
        return payload

    # 在解码器前计数。只有解码输出限额时，无输出的压缩块仍可无限消耗传输。
    stream = response.stream
    assert isinstance(stream, httpx2.SyncByteStream)
    response.stream = _BoundedWireStream(stream, wire_limit, declared)
    buffer = bytearray()
    try:
        for chunk in response.iter_bytes():
            if len(buffer) + len(chunk) > limit:
                raise _BodyTooLarge
            buffer.extend(chunk)
        return bytes(buffer)
    finally:
        # 还原客户端原有包装，使响应关闭后的传输耗时仍可读。
        response.stream = stream
