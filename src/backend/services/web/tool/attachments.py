"""复用日志导出的私有 BKRepo 存储 API 工具附件。"""
import logging
import time
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass
from datetime import datetime
from email.utils import parsedate_to_datetime
from tempfile import SpooledTemporaryFile
from threading import BoundedSemaphore
from urllib.parse import quote, urljoin
from uuid import UUID

from billiard.exceptions import SoftTimeLimitExceeded
from bkstorages.backends.bkrepo import TIMEOUT_THRESHOLD, RequestError
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.files import File
from django.utils import timezone
from gevent import Timeout, monkey
from requests.structures import CaseInsensitiveDict
from rest_framework.exceptions import NotFound

from core.exceptions import ApiResultError
from services.web.query.utils.storage import LogExportStorage
from services.web.tool.constants import ToolExecutionStatus
from services.web.tool.executor.http_response import iter_http_body
from services.web.tool.models import ToolExecution, ToolExecutionAttachment

_PREFIX = "api_tool_attachments"
_SPOOL_MEMORY_LIMIT = 1024 * 1024
_DOWNLOAD_SLOTS = BoundedSemaphore(settings.API_TOOL_ATTACHMENT_CONCURRENCY)
_sdk_logger = logging.getLogger("bkstorages.backends.bkrepo")


class AttachmentRepositoryUnverified(ImproperlyConfigured):
    """An upload requires an affirmative private-repository check."""


class _DownloadFile(File):
    def __init__(self, file, cleanup):
        super().__init__(file)
        self._cleanup = cleanup

    def close(self):
        self._cleanup.close()


@dataclass(frozen=True)
class AttachmentOrphan:
    storage_key: str
    last_modified: datetime
    size_bytes: int


class _BKRepoCurlFilter(logging.Filter):
    def filter(self, record):
        return not (
            isinstance(record.msg, str)
            and record.msg.startswith(("Equivalent curl command:", "Calling BkRepo, the equivalent curl command:"))
        )


def _storage():
    # 上传和删除都经过 SDK 响应校验，过滤其中包含存储认证信息的 curl 日志。
    if not any(isinstance(log_filter, _BKRepoCurlFilter) for log_filter in _sdk_logger.filters):
        _sdk_logger.addFilter(_BKRepoCurlFilter())
    return LogExportStorage()


def private_attachment_storage():
    """仓库明确为私有后才允许上传，附件访问需经过执行记录鉴权。"""
    storage = _storage()
    try:
        metadata = storage.client.get_bucket_metadata()
    except SoftTimeLimitExceeded:
        raise
    except Exception:
        raise AttachmentRepositoryUnverified("Could not verify API tool attachment repository privacy") from None
    if not isinstance(metadata, dict) or metadata.get("public") is not False:
        raise AttachmentRepositoryUnverified("API tool attachment repository privacy must be verified")
    return storage


def attachment_key(execution_id, attachment_id, *, storage):
    """保存含存储根路径的物理键，下载和清理时直接使用。"""
    return storage._full_path(f"{_PREFIX}/{execution_id}/{attachment_id}")


def write_attachment(key, spool, *, storage):
    """Upload a bounded spool to the storage verified for this attachment group."""
    spool.seek(0)
    # 无名的 Django File 会被 Requests 当作空对象，内存缓冲也需要文件名。
    content = File(spool, name="attachment")
    # 空文件用 bytes 传给 SDK，使请求携带 Content-Length: 0。
    storage.client.upload_fileobj(content if content.size else b"", key=key, allow_overwrite=False)


def delete_attachment(key):
    _storage().client.delete_file(key)


def open_attachment(storage_key, *, expected_size):
    """校验完整读体后再交给 HTTP 响应，临时文件关闭时释放下载名额。"""
    if not 0 <= expected_size <= settings.API_TOOL_ATTACHMENT_MAX_FILE_BYTES:
        raise ApiResultError(message="工具附件大小超出限制")
    if not _DOWNLOAD_SLOTS.acquire(blocking=False):
        raise ApiResultError(message="附件下载繁忙，请稍后重试")
    try:
        with ExitStack() as cleanup:
            cleanup.callback(_DOWNLOAD_SLOTS.release)
            file = cleanup.enter_context(SpooledTemporaryFile(max_size=_SPOOL_MEMORY_LIMIT, mode="w+b"))
            client = _storage().client
            # 对齐 SDK 上传使用的根路径，忽略 endpoint_url 上的额外前缀。
            repository = f"{quote(client.project, safe='')}/{quote(client.bucket, safe='')}"
            path = f"/generic/{repository}/{quote(storage_key, safe='/')}"
            url = urljoin(client.endpoint_url, path)
            budget = settings.API_TOOL_ATTACHMENT_DOWNLOAD_TIMEOUT
            deadline = time.monotonic() + budget
            timed_out = ApiResultError(message="读取工具附件超时")
            with ExitStack() as request:
                with Timeout(budget, timed_out) if monkey.is_module_patched("socket") else nullcontext():
                    response = request.enter_context(
                        client.get_client().get(
                            url, stream=True, allow_redirects=False, timeout=min(TIMEOUT_THRESHOLD, budget)
                        )
                    )
                if response.status_code == 404:
                    raise NotFound()
                if response.status_code != 200:
                    raise ApiResultError(message="读取工具附件失败")
                for chunk in iter_http_body(response, deadline=deadline, timeout_error=timed_out):
                    if file.tell() + len(chunk) > expected_size:
                        raise ApiResultError(message="工具附件大小与执行记录不一致")
                    file.write(chunk)
            if file.tell() != expected_size:
                raise ApiResultError(message="工具附件传输不完整")
            file.seek(0)
            return _DownloadFile(file, cleanup.pop_all())
    except OSError:
        raise ApiResultError(message="读取工具附件失败") from None


def _canonical_uuid(name):
    try:
        return str(UUID(name)) == name
    except (AttributeError, TypeError, ValueError):
        return False


def _orphan_metadata(storage, key, older_than):
    try:
        metadata = CaseInsensitiveDict(storage.client.get_file_metadata(key))
    except RequestError as error:
        # 对账期间已消失的对象无需上报。
        if str(error.code) != "404":
            raise
        return None
    try:
        modified = parsedate_to_datetime(metadata["Last-Modified"])
        size = int(metadata["Content-Length"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if timezone.is_aware(modified) and modified < older_than and size >= 0:
        return AttachmentOrphan(key, modified, size)
    return None


def reconcile_attachment_orphans(*, older_than):
    """列出超过时间阈值的未登记对象，只读对账私有仓库的附件前缀。"""
    if timezone.is_naive(older_than):
        raise ValueError("Attachment reconciliation cutoff must include a time zone")
    storage = private_attachment_storage()
    directories, _ = storage.listdir(_PREFIX)
    for execution_id in sorted(set(filter(_canonical_uuid, directories))):
        # 默认 manager 隐藏软删执行，仍在途的软删执行也可能有未发布附件。
        if ToolExecution._base_manager.filter(
            uid=execution_id, status__in=(ToolExecutionStatus.SUBMITTING, ToolExecutionStatus.PROCESSING)
        ).exists():
            continue
        _, files = storage.listdir(f"{_PREFIX}/{execution_id}")
        keys = {attachment_key(execution_id, name, storage=storage) for name in files if _canonical_uuid(name)}
        published = set(
            ToolExecutionAttachment.objects.filter(storage_key__in=keys).values_list("storage_key", flat=True)
        )
        for key in sorted(keys - published):
            if orphan := _orphan_metadata(storage, key, older_than):
                yield orphan
