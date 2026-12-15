"""Shared request and response handling for the audit ES searches."""

from collections.abc import Mapping
from datetime import timedelta
from functools import wraps

from bk_resource import resource
from django.utils import timezone
from django.utils.translation import gettext
from rest_framework.exceptions import ValidationError
from rest_framework.settings import api_settings

from apps.exceptions import MetaConfigNotExistException


def reject_es_target_fields(data):
    if not isinstance(data, Mapping):
        return
    errors = {field: [gettext("由服务端配置，不能通过请求指定。")] for field in ("index_set_id", "storage_cluster_id") if field in data}
    if errors:
        raise ValidationError(errors)


def reject_es_target_query_params(view_func):
    @wraps(view_func)
    def wrapper(view, request, *args, **kwargs):
        reject_es_target_fields(request.query_params)
        return view_func(view, request, *args, **kwargs)

    return wrapper


def es_config_id(value):
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        try:
            value = int(value)
        except ValueError as exc:
            raise MetaConfigNotExistException(message=gettext("日志检索配置无效。")) from exc
    if type(value) is not int or value <= 0:
        raise MetaConfigNotExistException(message=gettext("日志检索配置无效。"))
    return value


def empty_es_search_page(search):
    return {
        "page": search["page"],
        "num_pages": search["page_size"],
        "total": 0,
        "results": [],
        "scroll_id": None,
    }


def search_es_page(search, *, earliest_start, fetch, parse_data):
    """Intersect the requested window with the data source's retention before calling BK-Log."""
    result = empty_es_search_page(search)
    end_time = search["end_time"]
    start_time = timezone.localtime(max(search["start_time"], earliest_start), timezone.get_default_timezone())
    # BK-Log receives second-resolution strings. Round the lower bound up to enforce retention.
    if start_time.microsecond:
        start_time = start_time.replace(microsecond=0) + timedelta(seconds=1)
    if start_time > end_time or (start_time == end_time and search.get("include_end_time") is False):
        return result

    params = dict(search)
    for key in ("page", "page_size", "scope_type", "scope_id", "bind_system_info"):
        params.pop(key, None)
    params.update(
        start_time=start_time.strftime(api_settings.DATETIME_FORMAT),
        end_time=end_time.strftime(api_settings.DATETIME_FORMAT),
    )
    response = fetch(**params)
    hits = response.get("hits", {})
    results = parse_data([hit["_source"] for hit in hits.get("hits", [])])
    if results and search["bind_system_info"]:
        systems = resource.meta.system_list(namespace=search["namespace"])
        system_map = {system["system_id"]: system for system in systems}
        for hit in results:
            hit["system_info"] = system_map.get(hit.get("system_id"), {})
    result.update(total=hits.get("total", 0), results=results, scroll_id=response.get("_scroll_id"))
    return result
