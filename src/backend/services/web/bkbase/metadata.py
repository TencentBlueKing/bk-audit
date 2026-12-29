"""组合结果表详情、字段和敏感级别。

逻辑 ID 从正式 ResultTable 查询解析实际项目，再读取 Dataset 业务字段。
不共享缓存带个人收藏状态的完整Dataset。
"""
import hashlib
import re
from concurrent.futures import FIRST_COMPLETED, CancelledError, ThreadPoolExecutor, wait
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from threading import Event
from time import monotonic

from bk_resource import api
from bk_resource.exceptions import APIRequestError
from blueapps.utils.logger import logger
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from requests.exceptions import ConnectionError as RequestConnectionError
from requests.exceptions import Timeout as RequestTimeout
from urllib3.exceptions import ReadTimeoutError

from api.bk_base_v4.default import READ_DEADLINE
from services.web.bkbase import table_capabilities
from services.web.bkbase.common import get_bkbase_context, get_resource_or_none
from services.web.bkbase.constants import (
    BKBaseVersion,
    TableBindingKind,
    VerifiedDatasetSensitivity,
)
from services.web.bkbase.exceptions import BKBaseReadTimeout, BKBaseResourceMappingError

LIST_READ_BUDGET_SECONDS = 50.0
_READ_CANCELLED = ContextVar("bkbase_list_read_cancelled", default=None)
_INCOMPLETE_CANDIDATES = ContextVar("bkbase_incomplete_candidates", default=None)


@contextmanager
def candidate_read_scope():
    """覆盖缓存写入阶段；工作线程共享本次候选不完整标记，不污染其他请求。"""
    token = _INCOMPLETE_CANDIDATES.set(Event())
    try:
        yield
    finally:
        _INCOMPLETE_CANDIDATES.reset(token)


def candidates_complete():
    """未确认的单表被排除时，禁止将剩余候选缓存成完整项目。"""
    incomplete = _INCOMPLETE_CANDIDATES.get()
    return incomplete is None or not incomplete.is_set()


def _unavailable_candidate(rt_id, reason, *, incomplete=True):
    """只记录逻辑表摘要和固定原因，不将业务表名或上游异常内容写入日志。"""
    marker = _INCOMPLETE_CANDIDATES.get()
    if incomplete and marker is not None:
        marker.set()
    logger.warning(
        "BKBase candidate unavailable: rt_hash=%s reason=%s", hashlib.sha256(rt_id.encode()).hexdigest()[:16], reason
    )


def is_missing_table_or_binding(error: APIRequestError) -> bool:
    """仅识别 V4 业务缺失响应，不能据此判定结果表已删除或允许接管资源。"""
    payload = error.data
    return (
        getattr(error, "http_status", None) in (None, 200)
        and isinstance(payload, dict)
        and payload.get("result") is False
        and "data" in payload
        and (
            str(payload.get("code")) == "1558025"
            or (
                str(payload.get("code")) == "1500102"
                and isinstance(payload["data"], dict)
                and payload["data"].get("err") == "resource not exists"
            )
        )
    )


def read_candidate_or_none(resource, **params):
    """候选读取可排除资源/绑定目标缺失；不能据此推断RT已删除或允许创建接管。"""
    try:
        return get_resource_or_none(resource, **params)
    except APIRequestError as error:
        if is_missing_table_or_binding(error):
            return None
        raise


def _remaining_read_time():
    """翻页、派发和返回前检查本次读取的取消信号及预算。"""
    cancelled = _READ_CANCELLED.get()
    if cancelled is not None and cancelled.is_set():
        raise CancelledError("BKBase list read cancelled")
    deadline = READ_DEADLINE.get()
    if deadline is None:
        return None
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise BKBaseReadTimeout()
    return remaining


def _is_request_timeout(error):
    """沿显式cause识别超时，兼容requests将响应体读超时包装为ConnectionError。"""
    visited = set()
    while error is not None and id(error) not in visited:
        visited.add(id(error))
        if isinstance(error, RequestTimeout) or (
            isinstance(error, RequestConnectionError) and error.args and isinstance(error.args[0], ReadTimeoutError)
        ):
            return True
        error = error.__cause__
    return False


@contextmanager
def list_read_scope():
    """嵌套调用和工作线程共享本次预算及取消信号，退出后恢复上下文。"""
    token, cancel_token = None, None
    if READ_DEADLINE.get() is None:
        token = READ_DEADLINE.set(monotonic() + LIST_READ_BUDGET_SECONDS)
    if _READ_CANCELLED.get() is None:
        cancel_token = _READ_CANCELLED.set(Event())
    try:
        _remaining_read_time()
        yield
        _remaining_read_time()
    except Exception as error:
        if not isinstance(error, BKBaseReadTimeout) and (
            _is_request_timeout(error) or (not _READ_CANCELLED.get().is_set() and monotonic() >= READ_DEADLINE.get())
        ):
            raise BKBaseReadTimeout() from error
        raise
    finally:
        if cancel_token is not None:
            _READ_CANCELLED.reset(cancel_token)
        if token is not None:
            READ_DEADLINE.reset(token)


def bounded_read_map(function, items, *, expand=None):
    """按入队顺序返回；初始批次全部完成后，同池读取expand派生的下一批。"""
    items = list(items)
    if not items:
        return []
    with list_read_scope():
        results = [None] * len(items)
        limit = settings.BKBASE_V4_LIST_READ_WORKERS
        if type(limit) is not int or limit <= 0:
            raise ImproperlyConfigured("BKBASE_V4_LIST_READ_WORKERS must be a positive integer")
        workers = limit if expand is not None else min(limit, len(items))
        executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="bkbase-list")
        pending, index = {}, 0
        following = []
        try:
            while index < len(items) or pending:
                _remaining_read_time()
                while index < len(items) and len(pending) < workers:
                    _remaining_read_time()
                    pending[executor.submit(copy_context().run, function, items[index])] = index
                    index += 1
                done, _ = wait(pending, timeout=_remaining_read_time(), return_when=FIRST_COMPLETED)
                if not done:
                    raise BKBaseReadTimeout()
                for future in done:
                    result = future.result()
                    results[pending[future]] = result
                    if expand is not None:
                        following.extend(expand(result))
                for future in done:
                    del pending[future]
                if not pending and index == len(items) and expand is not None:
                    items.extend(following)
                    results.extend([None] * len(following))
                    expand = None
            return results
        except BaseException:
            # 先阻止已运行任务继续翻页，再等待在途GET；主线程保留首个错误。
            _READ_CANCELLED.get().set()
            raise
        finally:
            for future in pending:
                future.cancel()
            executor.shutdown(wait=True, cancel_futures=True)


# Raw 单页大小：页数越少，expand 串行轮数越少；大页响应实测仍快。
RAW_PAGE_SIZE = 600


def _validate_raw_pages_complete(pages, *, expect_empty=False):
    """按 Raw 契约核对分页完整性：有 total 时汇总条数必须与之一致；零页时列表必须为空。"""
    totals, count = set(), 0
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("list"), list):
            raise BKBaseResourceMappingError(message="Invalid raw Dataset list response")
        if expect_empty and page["list"]:
            raise BKBaseResourceMappingError(message="Raw Dataset data with zero pages_num")
        count += len(page["list"])
        if "total" in page:
            total = page["total"]
            if type(total) is not int or total < 0:
                raise BKBaseResourceMappingError(message="Invalid raw Dataset total")
            totals.add(total)
    if len(totals) > 1:
        raise BKBaseResourceMappingError(message="Raw Dataset total changed")
    if totals and count != next(iter(totals)):
        raise BKBaseResourceMappingError(message="Raw Dataset pagination incomplete")


def list_raw_pages(read_page, namespaces):
    """按项目并发读取 Raw 全部分页：首屏拿页数，同池派生剩余页，缺页及条数不一致即失败。"""

    def read(task):
        namespace, page = task
        response = read_page(namespace, page)
        if not isinstance(response, dict) or type(response.get("pages_num")) is not int or response["pages_num"] < 0:
            raise BKBaseResourceMappingError(message="Invalid raw Dataset pages_num")
        return namespace, page, response["pages_num"], response

    def expand(result):
        namespace, page, pages_num, _ = result
        if page != 1:
            return []
        return [(namespace, next_page) for next_page in range(2, pages_num + 1)]

    results = bounded_read_map(read, [(name, 1) for name in namespaces], expand=expand)
    pages = {name: {} for name in namespaces}
    for namespace, page, pages_num, response in results:
        if page in pages[namespace]:
            raise BKBaseResourceMappingError(message="Repeated raw Dataset page")
        pages[namespace][page] = (pages_num, response)
    batches = []
    for namespace in namespaces:
        found = pages[namespace]
        if 1 not in found:
            raise BKBaseResourceMappingError(message="Missing raw Dataset first page")
        expected = found[1][0]
        if expected == 0:
            # 零页也不能把矛盾数据当成空项目：list 必须为空，提供 total 时必须为 0。
            _validate_raw_pages_complete([found[1][1]], expect_empty=True)
            batches.append([])
            continue
        if sorted(found) != list(range(1, expected + 1)):
            raise BKBaseResourceMappingError(message="Missing raw Dataset page")
        if any(pages_num != expected for pages_num, _ in found.values()):
            raise BKBaseResourceMappingError(message="Raw Dataset pages_num changed")
        page_responses = [found[page][1] for page in range(1, expected + 1)]
        _validate_raw_pages_complete(page_responses)
        batches.append(page_responses)
    return batches


def _context(context):
    return context if context is not None else get_bkbase_context()


def _result_table_info(context, result_table_id):
    """只在本次候选展开中复用原始RT；权限列表及不同请求之间不共享。"""
    cache = context.get("_result_table_info")
    key = (context["tenant"], result_table_id)
    if cache is not None and key in cache:
        return cache[key]
    result = api.bk_base_v4.result_table_info(tenant=context["tenant"], result_table_id=result_table_id)
    if cache is not None:
        cache[key] = result
    return result


def is_valid_result_table_id(value):
    """V4 逻辑结果表 ID 只包含业务 ID 和表名，不包含前端级联选项的类型前缀。"""
    return isinstance(value, str) and re.fullmatch(r"[0-9]+_[A-Za-z0-9_]+", value) is not None


def result_table_identity(context, result):
    """优先使用显式逻辑ID解析结果表身份，校验租户、标签和完整引用。"""
    if (
        not isinstance(result, dict)
        or result.get("kind", "ResultTable") != "ResultTable"
        or not isinstance(result.get("metadata"), dict)
        or not isinstance(result.get("spec"), dict)
    ):
        raise BKBaseResourceMappingError(message="Invalid ResultTable info")
    metadata, spec = result["metadata"], result["spec"]
    if any(not isinstance(metadata.get(key), str) or not metadata[key] for key in ("tenant", "namespace", "name")):
        raise BKBaseResourceMappingError(message="Incomplete ResultTable identity")
    if metadata["tenant"] != context.get("tenant"):
        raise BKBaseResourceMappingError(message="ResultTable tenant mismatch")
    labels = metadata.get("labels", {})
    if not isinstance(labels, dict):
        raise BKBaseResourceMappingError(message="Invalid ResultTable labels")
    logical_id = spec.get("predefiendResultTableId")
    biz_id = spec.get("bizId")
    if biz_id is not None and (isinstance(biz_id, bool) or not re.fullmatch(r"[0-9]+", str(biz_id))):
        raise BKBaseResourceMappingError(message="Invalid ResultTable business identity")
    if logical_id in (None, "") and biz_id is not None:
        logical_id = f"{biz_id}_{metadata['name'].replace('-', '_')}"
    label_id = labels.get("result_table_id")
    if logical_id in (None, ""):
        logical_id = label_id
    if not is_valid_result_table_id(logical_id):
        raise BKBaseResourceMappingError(message="Missing or invalid ResultTable logical identity")
    if label_id not in (None, "", logical_id):
        raise BKBaseResourceMappingError(message="Conflicting ResultTable logical identities")
    return {"kind": "ResultTable", **{key: metadata[key] for key in ("tenant", "namespace", "name")}}, logical_id


def get_result_table_ref(context, result_table_id):
    """按逻辑 ID 解析同租户任意项目的权威引用，不依赖存储绑定。"""
    if (
        not is_valid_result_table_id(result_table_id)
        or not isinstance(context.get("tenant"), str)
        or not context["tenant"]
    ):
        raise BKBaseResourceMappingError(message="Invalid ResultTable logical ID or tenant")
    result = _result_table_info(context, result_table_id)
    ref, logical_id = result_table_identity(context, result)
    if logical_id != result_table_id:
        raise BKBaseResourceMappingError(message="ResultTable logical identity mismatch")
    return ref


def get_source_capabilities(result_table_id, *, context=None):
    """从正式结果表和就绪 Binding 读取输入能力，避免借用 V3 表分类。"""
    context = _context(context)
    if not is_valid_result_table_id(result_table_id):
        raise BKBaseResourceMappingError(message="Invalid ResultTable logical ID")
    if not isinstance(context.get("tenant"), str) or not context["tenant"]:
        raise BKBaseResourceMappingError(message="Missing ResultTable tenant")
    result = _result_table_info(context, result_table_id)
    ref, logical_id = result_table_identity(context, result)
    if logical_id != result_table_id:
        raise BKBaseResourceMappingError(message="ResultTable logical identity mismatch")
    capabilities = table_capabilities.parse_bindings(result, ref)
    if not capabilities["channel"]:
        # Dataset 允许存储视角匹配不到时回退，须同时确认逻辑表、kind 和 storage_type。
        channel = get_resource_or_none(
            api.bk_base_v4.dataset_detail,
            tenant=context["tenant"],
            namespace=ref["namespace"],
            dataset_name=result_table_id,
            storage_type="channel",
        )
        if channel is None:
            return capabilities
        if not isinstance(channel, dict) or channel.get("dataset_name") != result_table_id:
            raise BKBaseResourceMappingError(message="Channel Dataset logical identity mismatch")
        capabilities["channel"] = (
            channel.get("kind") == TableBindingKind.CHANNEL and channel.get("storage_type") == "channel"
        )
    return capabilities


def get_result_tables_with_capabilities(result_table_ids, *, context=None, allow_unavailable=False, skip_missing=False):
    """候选按正式RT归属读取；skip_missing只排除缺失资源，不放宽身份或Binding校验。"""
    context = {**_context(context), "_result_table_info": {}}
    identifiers = list(dict.fromkeys(result_table_ids))

    def read_strict(rt_id):
        return get_result_table(rt_id, related=[], context=context), get_source_capabilities(rt_id, context=context)

    def read(rt_id):
        if not allow_unavailable:
            result = read_candidate_or_none(read_strict, rt_id=rt_id) if skip_missing else read_strict(rt_id)
            if result is None:
                _unavailable_candidate(rt_id, "candidate_resource_unavailable")
            return result
        try:
            ref = get_resource_or_none(get_result_table_ref, context=context, result_table_id=rt_id)
            if ref is None:
                _unavailable_candidate(rt_id, "formal_not_found")
                return None
            selected = {**context, "rt_namespaces": {rt_id: ref["namespace"]}}
            table = get_resource_or_none(get_result_table, result_table_id=rt_id, related=[], context=selected)
            if table is None:
                _unavailable_candidate(rt_id, "dataset_not_found")
                return None
            capabilities = get_source_capabilities(rt_id, context=selected)
        except BKBaseResourceMappingError:
            # 仅候选投影隔离身份/Binding不相符；直接能力读取及构图仍严格校验。
            _unavailable_candidate(rt_id, "invalid_identity_or_binding")
            return None
        if capabilities["hdfs_unknown"]:
            _unavailable_candidate(rt_id, "unconfirmed_hdfs")
        elif not (capabilities["channel"] or capabilities["redis"] or capabilities["hdfs_dimensions"]):
            _unavailable_candidate(rt_id, "unsupported_input", incomplete=False)
        return table, capabilities

    return [result for result in bounded_read_map(read, identifiers) if result is not None]


def _dataset_namespace(context, result_table_id):
    """优先沿用可信项目映射，缺失时读取正式逻辑结果表身份。"""
    namespace = context.get("rt_namespaces", {}).get(result_table_id)
    if namespace is None:
        namespace = get_result_table_ref(context, result_table_id)["namespace"]
    if not context.get("tenant") or not isinstance(namespace, str) or not namespace:
        raise BKBaseResourceMappingError(message="Missing trusted dataset namespace")
    return namespace


def get_result_table(result_table_id, related=None, *, context=None):
    """读取单表元数据，保留现有业务字段。"""
    context = _context(context)
    params = {"result_table_id": result_table_id}
    if related is not None:
        params["related"] = list(related)
    if context["version"] == BKBaseVersion.V3:
        return api.bk_base.get_result_table(**params)
    namespace = _dataset_namespace(context, result_table_id)
    prefix, separator, suffix = result_table_id.partition("_")
    if not separator or not prefix.isascii() or not prefix.isdecimal() or not suffix:
        raise BKBaseResourceMappingError(message="Invalid dataset name")
    result = api.bk_base_v4.dataset_detail(tenant=context["tenant"], namespace=namespace, dataset_name=result_table_id)
    if not isinstance(result, dict) or result.get("dataset_name") != result_table_id:
        raise BKBaseResourceMappingError(message=f"Invalid metadata for {result_table_id}")
    projected = {
        "result_table_id": result_table_id,
        "result_table_name": result.get("dataset_alias", ""),
        "result_table_name_alias": result.get("dataset_alias", ""),
        "bk_biz_id": int(prefix),
        "data_set_type": result.get("data_set_type"),
    }
    if "fields" in result:
        if not isinstance(result["fields"], list):
            raise BKBaseResourceMappingError(message=f"Invalid fields for {result_table_id}")
        projected["fields"] = result["fields"]
    if related is None or "storages" in related:
        rows = list_datasets({**context, "namespace": namespace}, dataset_name=result_table_id)
        storages = {}
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("dataset_name"), str):
                raise BKBaseResourceMappingError(message="Invalid dataset list row")
            if row["dataset_name"] != result_table_id:
                continue
            kind = row.get("storage_type")
            if not isinstance(kind, str):
                raise BKBaseResourceMappingError(message="Invalid dataset storage type")
            if kind:
                storages[kind] = {"storage_type": kind}
        projected["storages"] = storages
    return projected


def get_result_tables(result_table_ids, related=None, *, context=None):
    """按输入ID关联结果，不依赖并发完成先后。"""
    context = _context(context)
    if context["version"] == BKBaseVersion.V3:
        params = {"result_table_ids": result_table_ids}
        if related is not None:
            params["related"] = related
        return api.bk_base.get_result_tables(**params)
    return [get_result_table(rt_id, related, context=context) for rt_id in result_table_ids]


def get_result_tables_bulk(requests):
    """保留旧批量分组的结果结构。"""
    context = get_bkbase_context()
    if context["version"] == BKBaseVersion.V3:
        return api.bk_base.get_result_tables.bulk_request(requests)
    return [get_result_tables(context=context, **params) for params in requests]


def get_rt_fields(result_table_id, *, context=None):
    """逻辑字段与实际存储schema不混用。"""
    context = _context(context)
    if context["version"] == BKBaseVersion.V3:
        return api.bk_base.get_rt_fields(result_table_id=result_table_id)
    result = get_result_table(result_table_id, related=["fields"], context=context)
    if not isinstance(result.get("fields"), list):
        raise BKBaseResourceMappingError(message=f"Missing fields for {result_table_id}")
    return result["fields"]


def get_rt_sensitivity(context, rt_id):
    """只返回敏感度，禁止把当前策略namespace猜作输入表归属。"""
    namespace = _dataset_namespace(context, rt_id)
    result = api.bk_base_v4.dataset_detail(tenant=context["tenant"], namespace=namespace, dataset_name=rt_id)
    sensitivity = result.get("sensitivity")
    if sensitivity in VerifiedDatasetSensitivity.values:
        # Dataset不提供业务角色成员，不能由敏感级别推断授权或补造成员。
        return {"level": sensitivity}
    raise BKBaseResourceMappingError(message=f"Missing or unsupported sensitivity for {rt_id}")


def get_sensitivity_info_via_dataset(**params):
    """维持业务敏感度入口，V4按可信引用查询Dataset。"""
    context = get_bkbase_context()
    if context["version"] == BKBaseVersion.V3:
        return api.bk_base.get_sensitivity_info_via_dataset(**params)
    return get_rt_sensitivity(context, params["data_set_id"])


def _dataset_page(context, page, *, user_request=None):
    """以固定身份读取一页 Raw 数据集，沿用本轮预算。"""
    if not context.get("tenant") or not context.get("namespace"):
        raise BKBaseResourceMappingError(message="Missing dataset namespace")
    _remaining_read_time()
    params = {
        "tenant": context["tenant"],
        "namespace": context["namespace"],
        "page": page,
        "page_size": RAW_PAGE_SIZE,
        "permissions": ["query"],
    }
    if user_request is not None:
        params["_request"] = user_request
        return api.bk_base_v4.user_dataset_list_raw(**params)
    return api.bk_base_v4.dataset_list_raw(**params)


def _dataset_rows(pages):
    """按页序汇总同一项目；同 RT 不同 type 合并为多个存储视角，不丢行。"""
    rows, identities, totals = [], set(), set()
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("list"), list):
            raise BKBaseResourceMappingError(message="Invalid raw Dataset list response")
        if "total" in page:
            if type(page["total"]) is not int or page["total"] < 0:
                raise BKBaseResourceMappingError(message="Invalid raw Dataset total")
            totals.add(page["total"])
        for item in page["list"]:
            if not isinstance(item, dict):
                raise BKBaseResourceMappingError(message="Invalid raw Dataset row")
            rt_id = item.get("name") or item.get("dataset_name")
            storage = item.get("type") or item.get("storage_type")
            if not isinstance(rt_id, str) or not rt_id or not isinstance(storage, str):
                raise BKBaseResourceMappingError(message="Invalid raw Dataset projection")
            identity = (rt_id, storage)
            if identity in identities:
                raise BKBaseResourceMappingError(message="Duplicate Dataset across pagination")
            identities.add(identity)
            rows.append(
                {
                    "dataset_name": rt_id,
                    "dataset_alias": item.get("alias") or item.get("dataset_alias"),
                    "storage_type": storage,
                    "permissions": item.get("permission_result") or item.get("permissions"),
                }
            )
    if len(totals) > 1:
        raise BKBaseResourceMappingError(message="Raw Dataset total changed")
    return rows


def _project_dataset_rows(context, namespaces, *, user_request=None):
    """按项目并发读取 Raw 全部分页，按项目/页序投影正式 Dataset 行。"""

    def read_page(namespace, page):
        return _dataset_page({**context, "namespace": namespace}, page, user_request=user_request)

    return [_dataset_rows(pages) for pages in list_raw_pages(read_page, namespaces)]


def list_datasets(context, *, dataset_name=None, user_request=None):
    """单项目入口读取 Raw 分页，精确 RT 在结果中按 name 过滤。"""
    namespace = context.get("namespace")
    if not context.get("tenant") or not isinstance(namespace, str) or not namespace:
        raise BKBaseResourceMappingError(message="Missing dataset namespace")
    rows = _project_dataset_rows(context, [namespace], user_request=user_request)[0]
    if dataset_name is not None:
        rows = [row for row in rows if row["dataset_name"] == dataset_name]
    return rows


@list_read_scope()
def list_project_datasets(context, namespaces, *, dataset_name=None, user_request=None):
    """全部项目首屏完成后，同池读取剩余页，按项目/页序返回完整集合。"""
    batches = _project_dataset_rows(context, list(namespaces), user_request=user_request)
    if dataset_name is not None:
        batches = [[row for row in rows if row["dataset_name"] == dataset_name] for rows in batches]
    return batches


def metadata_cache_scope():
    """正式结果表元数据按租户隔离，个人 Dataset 权限不放共享缓存。"""
    context = get_bkbase_context()
    return f"v4:{context['tenant']}" if context["version"] == BKBaseVersion.V4 else ""
