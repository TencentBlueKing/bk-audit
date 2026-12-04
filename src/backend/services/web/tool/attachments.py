"""Store API-tool attachments in the private BKRepo used by log export."""
import logging
from urllib.parse import quote

import requests
from bkstorages.backends.bkrepo import TIMEOUT_THRESHOLD
from django.core.exceptions import ImproperlyConfigured
from django.core.files import File
from rest_framework.exceptions import NotFound

from core.exceptions import ApiResultError
from services.web.query.utils.storage import LogExportStorage

_PREFIX = "api_tool_attachments"
_READ_SIZE = 64 * 1024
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
    content = File(spool)
    # An empty bytes body emits Content-Length: 0 instead of using chunked transfer.
    storage.client.upload_fileobj(content if content.size else b"", key=key, allow_overwrite=False)


def delete_attachment(key):
    _storage().client.delete_file(key)


class _BKRepoReadStream:
    """Django owns close() even if the client disconnects before reading the first chunk."""

    def __init__(self, response):
        self.response = response

    def __iter__(self):
        try:
            yield from (chunk for chunk in self.response.iter_content(chunk_size=_READ_SIZE) if chunk)
        finally:
            self.close()

    def close(self):
        self.response.close()


def open_attachment(storage_key):
    """Open a bounded authenticated BKRepo GET after the caller checks ownership."""
    client = _storage().client
    url = (
        f"{client.endpoint_url}/generic/{quote(client.project, safe='')}/{quote(client.bucket, safe='')}/"
        f"{quote(storage_key, safe='/')}"
    )
    try:
        response = client.get_client().get(url, stream=True, allow_redirects=False, timeout=TIMEOUT_THRESHOLD)
    except requests.RequestException:
        raise ApiResultError("读取工具附件失败") from None
    if response.status_code != 200:
        response.close()
        if response.status_code == 404:
            raise NotFound()
        raise ApiResultError("读取工具附件失败")
    return _BKRepoReadStream(response)
