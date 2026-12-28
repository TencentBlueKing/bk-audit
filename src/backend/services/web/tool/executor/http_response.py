"""逐段解析 API 工具响应，超出内存缓冲的附件写入临时文件。"""
import json
import math
import re
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import nullcontext
from dataclasses import dataclass, field
from io import BytesIO
from itertools import chain
from pathlib import PurePosixPath
from tempfile import SpooledTemporaryFile
from threading import BoundedSemaphore
from typing import Any, BinaryIO

import requests
from django.conf import settings
from django.utils.translation import gettext
from gevent import Timeout, monkey
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.http import parse_options_header
from werkzeug.sansio.multipart import (
    Data,
    Epilogue,
    Event,
    Field,
    File,
    MultipartDecoder,
    NeedData,
)

from core.utils.tool_errors import error_message
from services.web.tool.constants import ApiResultKind, ApiToolErrorType
from services.web.tool.executor.model import ApiToolExecuteResult

_READ_SIZE = 64 * 1024
_SPOOL_SIZE = 1024 * 1024
_STANDALONE_FILES = {
    "application/msword": "report.doc",
    "application/octet-stream": "report.bin",
    "application/pdf": "report.pdf",
    "application/vnd.ms-excel": "report.xls",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "report.pptx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "report.xlsx",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "report.docx",
    "application/x-zip-compressed": "report.bin",
    "application/zip": "report.zip",
    "image/gif": "report.bin",
    "image/jpeg": "report.bin",
    "image/png": "report.bin",
    "image/webp": "report.bin",
    "text/csv": "report.csv",
    "text/markdown": "report.md",
    "text/plain": "report.txt",
}
_MIME_BOUNDARY = re.compile(r"[0-9A-Za-z'()+_,./:=? -]{1,70}")
_MEDIA_TYPE = re.compile(r"[a-zA-Z0-9!#$%&'*+.^_`|~-]+/[a-zA-Z0-9!#$%&'*+.^_`|~-]+")
_FILE_SLOTS = BoundedSemaphore(settings.API_TOOL_ATTACHMENT_CONCURRENCY)
_DEFAULT_FILENAMES = {**_STANDALONE_FILES, "application/json": "result.json", "text/html": "report.html"}


FileHandler = Callable[[BinaryIO, dict], None]


class ApiHttpPayloadError(Exception):
    """可返回给用户的解析错误。retryable 只用于已受理任务的下次查询。"""

    def __init__(self, message, *, retryable=False):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class ApiHttpPayload:
    """解析结果只持有 JSON 和文件元数据，文件正文通过回调转存。"""

    kind: ApiResultKind | None
    result: object = None
    attachments: list[dict] = field(default_factory=list)
    non_json_excerpt: str = ""
    json_bytes: int | None = None


def read_legacy_sync_json(response: requests.Response) -> ApiHttpPayload:
    """旧执行按 Requests 的字符集和 JSON 语义处理响应。"""
    try:
        return ApiHttpPayload(ApiResultKind.JSON, response.json())
    except ValueError:
        return _non_json_payload(response)


def _non_json_payload(response: requests.Response) -> ApiHttpPayload:
    return ApiHttpPayload(
        None, non_json_excerpt=(response.text or "")[: settings.API_TOOL_EXECUTE_DEFAULT_MAX_RETURN_CHAR]
    )


def legacy_sync_result(status_code: int, payload: ApiHttpPayload) -> ApiToolExecuteResult:
    """保留旧同步工具对非 JSON 响应的错误类型和正文摘要。"""
    return ApiToolExecuteResult(
        status_code=status_code,
        result=payload.result,
        err_type=ApiToolErrorType.NONE if payload.kind == ApiResultKind.JSON else ApiToolErrorType.NON_JSON_RESPONSE,
        message=payload.non_json_excerpt if 200 <= status_code < 300 else error_message(payload.non_json_excerpt),
    )


def _file_limits(scope: str) -> int:
    return settings.API_TOOL_ATTACHMENT_MAX_FILE_BYTES if scope == "file" else settings.API_TOOL_HTTP_MAX_JSON_BYTES


def iter_http_body(response: requests.Response, *, deadline: float | None, timeout_error: Exception) -> Iterator[bytes]:
    """在读体前、读体后及 EOF 校验绝对时限，协作式网络读取还可被截止时间打断。"""
    chunks = iter(response.iter_content(chunk_size=_READ_SIZE))
    cooperative_socket = deadline is not None and monkey.is_module_patched("socket")
    while True:
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            raise timeout_error
        with Timeout(remaining, timeout_error) if cooperative_socket else nullcontext():
            chunk = next(chunks, None)
        if deadline is not None and time.monotonic() >= deadline:
            raise timeout_error
        if chunk is None:
            return
        if chunk:
            yield chunk


def _chunks(response: requests.Response, deadline: float | None) -> Iterator[bytes]:
    """解压后的字节数才是本次实际消耗，不能只依赖 Content-Length。"""
    total = 0
    try:
        timeout_error = ApiHttpPayloadError(gettext("读取上游结果超时"), retryable=True)
        for chunk in iter_http_body(response, deadline=deadline, timeout_error=timeout_error):
            total += len(chunk)
            if total > settings.API_TOOL_ATTACHMENT_MAX_RESPONSE_BYTES:
                raise ApiHttpPayloadError(gettext("上游结果总大小超出限制"))
            yield chunk
    except requests.RequestException:
        raise ApiHttpPayloadError(gettext("读取上游结果中断"), retryable=True) from None


def _read_spool(spool: BinaryIO, limit: int, chunk: bytes, length: int) -> int:
    length += len(chunk)
    if length > limit:
        raise ApiHttpPayloadError(gettext("上游文件或 JSON 结果大小超出限制"))
    spool.write(chunk)
    return length


def normalize_filename(original: str | None, media_type: str) -> str:
    if original:
        filename = PurePosixPath(original.replace("\\", "/")).name
        filename = "".join(char for char in filename if char.isprintable()).strip()[:255]
        if filename not in {"", ".", ".."}:
            return filename
    return _DEFAULT_FILENAMES.get(media_type, "report.bin")


def _content_type(value: str) -> tuple[str, str]:
    media_type, _ = parse_options_header(value)
    if not _MEDIA_TYPE.fullmatch(media_type) or len(value) > 255 or any(ord(char) < 32 for char in value):
        return "application/octet-stream", "application/octet-stream"
    return media_type.lower(), value


def _file_metadata(headers: Mapping[str, str], size: int) -> dict:
    media_type, content_type = _content_type(headers.get("Content-Type", "application/octet-stream"))
    _, options = parse_options_header(headers.get("Content-Disposition", ""))
    return {
        "filename": normalize_filename(options.get("filename"), media_type),
        "content_type": content_type,
        "size_bytes": size,
    }


def _read_attachment(spool: BinaryIO, headers: Mapping[str, str], size: int, on_file: FileHandler | None) -> dict:
    """试调只取元数据。完整执行必须在回调返回前读完文件，随后临时文件会关闭。"""
    metadata = _file_metadata(headers, size)
    if on_file is not None:
        spool.seek(0)
        on_file(spool, metadata)
    return metadata


def _read_json(raw: bytes | bytearray) -> Any:
    try:
        return json.loads(raw, parse_constant=_finite_float, parse_float=_finite_float)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ApiHttpPayloadError(gettext("上游返回无效的 JSON")) from None


def _finite_float(value: str) -> float:
    # parse_constant 只处理 NaN、Infinity 等字面量，1e400 这类合法指数也会溢出为无穷值。
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON number")
    return number


def _read_sync_json(raw: bytes | bytearray, encoding: str | None) -> ApiHttpPayload:
    # 只把已限量读取的响应体交给 Requests，复用旧同步执行的字符集检测和 JSON 解码。
    buffered = requests.Response()
    buffered.encoding = encoding
    with BytesIO(raw) as body:
        buffered.raw = body
        try:
            return ApiHttpPayload(
                ApiResultKind.JSON,
                buffered.json(parse_constant=_finite_float, parse_float=_finite_float),
                json_bytes=len(raw),
            )
        except requests.exceptions.JSONDecodeError:
            return _non_json_payload(buffered)
        except (ValueError, RecursionError):
            raise ApiHttpPayloadError(gettext("上游返回无效的 JSON")) from None


def _decode_events(chunks: Iterable[bytes], boundary: bytes) -> Iterator[Event]:
    """最后向解码器发送 EOF，区分连接提前断开与已经读到的非法分段。"""
    # 各个分片的文件内容写入临时文件，内存只缓存解码器正在处理的边界与头部。
    decoder = MultipartDecoder(
        boundary, max_form_memory_size=_READ_SIZE * 2, max_parts=settings.API_TOOL_ATTACHMENT_MAX_FILES + 1
    )
    for chunk in chain(chunks, (None,)):
        try:
            decoder.receive_data(chunk)
            while True:
                event = decoder.next_event()
                if isinstance(event, NeedData):
                    break
                yield event
                if isinstance(event, Epilogue):
                    return
        except RequestEntityTooLarge:
            raise ApiHttpPayloadError(gettext("Multipart 结果头部或文件数量超出限制")) from None
        except (ValueError, UnicodeError):
            raise ApiHttpPayloadError(gettext("上游 Multipart 响应不完整或格式无效"), retryable=chunk is None) from None
    raise ApiHttpPayloadError(gettext("上游 Multipart 缺少结束边界"))


def _parse_multipart(chunks: Iterable[bytes], boundary: str | None, on_file: FileHandler | None) -> ApiHttpPayload:
    """按分段顺序消费，任一时刻只缓冲一个文件。JSON 结果允许为 null，故用字节数判断是否已有结果。"""
    if not boundary or not _MIME_BOUNDARY.fullmatch(boundary) or boundary.endswith(" "):
        raise ApiHttpPayloadError(gettext("上游 Multipart 缺少有效边界"))
    attachments = []
    result = None
    json_bytes = None
    active = None
    try:
        for event in _decode_events(chunks, boundary.encode("ascii")):
            if isinstance(event, (File, Field)):
                headers = event.headers
                media_type, _ = _content_type(headers.get("Content-Type", ""))
                disposition, _ = parse_options_header(headers.get("Content-Disposition", ""))
                disposition = disposition.lower()
                encoding = headers.get("Content-Transfer-Encoding", "binary").lower()
                if encoding not in {"binary", "8bit", "7bit"}:
                    raise ApiHttpPayloadError(gettext("不支持 Multipart 文件的传输编码"))
                scope = "file" if disposition == "attachment" else "json"
                if scope == "file":
                    if len(attachments) >= settings.API_TOOL_ATTACHMENT_MAX_FILES:
                        raise ApiHttpPayloadError(gettext("上游文件数量超出限制"))
                elif disposition != "inline" or media_type != "application/json" or json_bytes is not None:
                    raise ApiHttpPayloadError(gettext("Multipart 只能包含一个显式 inline JSON 结果及独立附件"))
                active = SpooledTemporaryFile(max_size=_SPOOL_SIZE, mode="w+b")
                size = 0
            elif isinstance(event, Data):
                if active is None:
                    raise ApiHttpPayloadError(gettext("上游 Multipart 响应格式无效"))
                size = _read_spool(active, _file_limits(scope), event.data, size)
                if not event.more_data:
                    if scope == "file":
                        attachments.append(_read_attachment(active, headers, size, on_file))
                    else:
                        active.seek(0)
                        result = _read_json(active.read())
                        json_bytes = size
                    active.close()
                    active = None
        if active is not None or (not attachments and json_bytes is None):
            raise ApiHttpPayloadError(gettext("上游 Multipart 响应没有完整结果"))
    finally:
        if active is not None:
            active.close()
    kind = ApiResultKind.JSON
    if attachments:
        kind = ApiResultKind.MIXED if json_bytes is not None else ApiResultKind.FILES
    return ApiHttpPayload(kind, result, attachments, json_bytes=json_bytes)


def parse_http_payload(
    response: requests.Response,
    *,
    on_file: FileHandler | None = None,
    deadline: float | None = None,
    legacy_sync_json: bool = False
) -> ApiHttpPayload:
    """根据 HTTP 状态和头部识别结果类型，逐个文件交给回调并释放临时文件。"""
    content_type = response.headers.get("Content-Type", "")
    media_type, options = parse_options_header(content_type)
    media_type = media_type.lower()
    disposition, _ = parse_options_header(response.headers.get("Content-Disposition", ""))
    success = 200 <= response.status_code < 300
    multipart = success and media_type == "multipart/mixed" and disposition.lower() != "attachment"
    file_response = success and (disposition.lower() == "attachment" or media_type in _STANDALONE_FILES)
    # 有些旧接口将 JSON 标为 text/plain，显式附件仍按文件处理。
    try_plain_json = legacy_sync_json and media_type == "text/plain" and disposition.lower() != "attachment"
    chunks = _chunks(response, deadline)
    # 仅附件占用并发槽，避免大文件并行转存耗尽临时磁盘，普通 JSON 不受此限制。
    slot = _FILE_SLOTS if multipart or file_response else nullcontext()
    if slot is _FILE_SLOTS and not slot.acquire(blocking=False):
        raise ApiHttpPayloadError(gettext("附件处理繁忙，请稍后重试"), retryable=True)
    try:
        if multipart:
            return _parse_multipart(chunks, options.get("boundary"), on_file)
        if file_response:
            with SpooledTemporaryFile(max_size=_SPOOL_SIZE, mode="w+b") as spool:
                size = 0
                file_limit = _file_limits("file")
                json_limit = _file_limits("json")
                limit = max(file_limit, json_limit) if try_plain_json else file_limit
                for chunk in chunks:
                    size = _read_spool(spool, limit, chunk, size)
                if try_plain_json and size <= json_limit:
                    spool.seek(0)
                    try:
                        payload = _read_sync_json(spool.read(), response.encoding)
                    except ApiHttpPayloadError:
                        pass
                    else:
                        if payload.kind is not None:
                            return payload
                if size > file_limit:
                    raise ApiHttpPayloadError(gettext("上游文件或 JSON 结果大小超出限制"))
                return ApiHttpPayload(
                    ApiResultKind.FILES, attachments=[_read_attachment(spool, response.headers, size, on_file)]
                )

        raw = bytearray()
        for chunk in chunks:
            if len(raw) + len(chunk) > settings.API_TOOL_HTTP_MAX_JSON_BYTES:
                raise ApiHttpPayloadError(gettext("上游 JSON 结果大小超出限制"))
            raw.extend(chunk)
        if legacy_sync_json:
            return _read_sync_json(raw, response.encoding)
        try:
            return ApiHttpPayload(ApiResultKind.JSON, _read_json(raw), json_bytes=len(raw))
        except ApiHttpPayloadError:
            if success and (media_type == "application/json" or media_type.endswith("+json")):
                raise
            excerpt = raw.decode(response.encoding or "utf-8", errors="replace")
            return ApiHttpPayload(None, non_json_excerpt=excerpt[: settings.API_TOOL_EXECUTE_DEFAULT_MAX_RETURN_CHAR])
    finally:
        if slot is _FILE_SLOTS:
            slot.release()
