"""Store API-tool attachments in the private BKRepo used by log export."""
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
    # Both uploads and deletes use the SDK response validator, which logs an authenticated curl at INFO.
    if not any(isinstance(log_filter, _BKRepoCurlFilter) for log_filter in _sdk_logger.filters):
        _sdk_logger.addFilter(_BKRepoCurlFilter())
    return LogExportStorage()


def private_attachment_storage():
    """Require an affirmative privacy check before preparing any physical object key."""
    storage = _storage()
    try:
        metadata = storage.client.get_bucket_metadata()
    except Exception:
        raise AttachmentRepositoryUnverified("Could not verify API tool attachment repository privacy") from None
    if not isinstance(metadata, dict) or metadata.get("public") is not False:
        raise AttachmentRepositoryUnverified("API tool attachment repository privacy must be verified")
    return storage


def attachment_key(execution_id, attachment_id, *, storage):
    """Resolve the physical key once so reading and cleanup do not reapply BKREPO_LOCATION."""
    return storage._full_path(f"{_PREFIX}/{execution_id}/{attachment_id}")


def write_attachment(key, spool, *, storage):
    """Upload a bounded spool to the storage verified for this attachment group."""
    spool.seek(0)
    # Django File is false without a name, so Requests would discard an in-memory spool.
    content = File(spool, name="attachment")
    # An empty bytes body emits Content-Length: 0 instead of using chunked transfer.
    storage.client.upload_fileobj(content if content.size else b"", key=key, allow_overwrite=False)


def delete_attachment(key):
    _storage().client.delete_file(key)


def open_attachment(storage_key, *, expected_size):
    """Fetch and verify the object before the caller sends a successful file response."""
    client = _storage().client
    # The SDK writes to the origin's generic endpoint even if endpoint_url contains a path.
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
