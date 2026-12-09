"""复用日志导出的私有 BKRepo 存储 API 工具附件。"""
import logging
from contextlib import ExitStack
from tempfile import SpooledTemporaryFile
from urllib.parse import quote, urljoin

from bkstorages.backends.bkrepo import TIMEOUT_THRESHOLD
from django.core.exceptions import ImproperlyConfigured
from django.core.files import File
from rest_framework.exceptions import NotFound

from core.exceptions import ApiResultError
from services.web.query.utils.storage import LogExportStorage

_PREFIX = "api_tool_attachments"
_READ_SIZE = 64 * 1024
_SPOOL_MEMORY_LIMIT = 1024 * 1024
_sdk_logger = logging.getLogger("bkstorages.backends.bkrepo")


class AttachmentRepositoryUnverified(ImproperlyConfigured):
    """An upload requires an affirmative private-repository check."""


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
    """先缓冲并校验长度，使下载中断或截断仍能返回平台 JSON 错误。"""
    client = _storage().client
    # 对齐 SDK 上传使用的根路径，忽略 endpoint_url 上的额外前缀。
    path = f"/generic/{quote(client.project, safe='')}/{quote(client.bucket, safe='')}/{quote(storage_key, safe='/')}"
    url = urljoin(client.endpoint_url, path)
    try:
        with ExitStack() as cleanup:
            file = cleanup.enter_context(SpooledTemporaryFile(max_size=_SPOOL_MEMORY_LIMIT, mode="w+b"))
            with client.get_client().get(
                url, stream=True, allow_redirects=False, timeout=TIMEOUT_THRESHOLD
            ) as response:
                if response.status_code == 404:
                    raise NotFound()
                if response.status_code != 200:
                    raise ApiResultError(message="读取工具附件失败")
                for chunk in response.iter_content(chunk_size=_READ_SIZE):
                    if file.tell() + len(chunk) > expected_size:
                        raise ApiResultError(message="工具附件大小与执行记录不一致")
                    file.write(chunk)
            if file.tell() != expected_size:
                raise ApiResultError(message="工具附件传输不完整")
            file.seek(0)
            cleanup.pop_all()
            return file
    except OSError:
        raise ApiResultError(message="读取工具附件失败") from None
