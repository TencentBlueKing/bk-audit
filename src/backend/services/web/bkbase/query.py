"""统一同步查询入口。

Query协议不随BKBASE_API_VERSION切换，复用已有V3 Resource及可配置action。
保留SQL、COUNT、批量顺序和调试地址；BKBase内部转发V4，失败直接传播。
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from time import perf_counter
from typing import TYPE_CHECKING, TypeVar

from bk_resource import api
from blueapps.utils.logger import logger
from opentelemetry.instrumentation.utils import suppress_instrumentation
from requests.exceptions import Timeout

if TYPE_CHECKING:
    from api.bk_base.default import DebugQuerySyncResource, QuerySyncResource

QueryResult = TypeVar("QueryResult", dict, list[dict])

# 只采集路由特征，不保存 SQL，也不对用户 SQL 做解析、校验或改写。
_SQL_NOISE = re.compile(r"""'(?:''|\\.|[^'\\])*'|"(?:""|\\.|[^"\\])*"|--[^\n]*|/\*.*?\*/""", re.S)
_TABLE = re.compile(r"\b(?:FROM|JOIN)\s+([\w.]+)", re.I)
_THEDATE = re.compile(r"\bthedate\s*(?:[=<>]|BETWEEN\b|IN\s*\()", re.I)


def _extract_query_metadata(params: dict, response: dict | None) -> dict:
    """仅记录 SQL 文本中的路由和分区条件特征，实际裁剪效果取决于执行计划。"""
    sql = _SQL_NOISE.sub(" ", params.get("sql") or "").replace("`", "")
    suffixes = set()
    for table in _TABLE.findall(sql):
        suffix = table.lower().rpartition(".")[2] if "." in table else ""
        suffixes.add(suffix if suffix in {"doris", "es", "hdfs"} else "bare")
    rows = response.get("list") if isinstance(response, dict) else None
    return {
        "prefer_storage": params.get("prefer_storage"),
        "table_suffixes": sorted(suffixes),
        "has_thedate_pruning": bool(_THEDATE.search(sql)),
        "rows": len(rows) if isinstance(rows, list) else None,
    }


def _is_timeout(error: Exception | None) -> bool:
    # bk_resource 将底层请求异常包装为 APIRequestError，网关超时则直接携带状态码。
    return (
        isinstance(error, (TimeoutError, Timeout))
        or isinstance(getattr(error, "__cause__", None), (TimeoutError, Timeout))
        or getattr(error, "status_code", None) in (408, 504)
    )


def _log_query(
    scene: str, requests: list[dict], responses: list[dict], took_ms: float, error: Exception | None
) -> None:
    # 失败时没有响应，仍保留每条请求的路由信息。异常正文可能包含 SQL，只记类型。
    event = {
        "scene": scene,
        "took_ms": round(took_ms, 2),
        "error": type(error).__name__ if error else None,
        "timeout": _is_timeout(error),
        "queries": [
            _extract_query_metadata(params, responses[i] if i < len(responses) else None)
            for i, params in enumerate(requests)
        ],
    }
    logger.info("[BKBaseQuery] %s", json.dumps(event, ensure_ascii=False))


def _execute_with_observation(scene: str, requests: list[dict], execute: Callable[[], QueryResult]) -> QueryResult:
    """单次 SDK 调用只计时一次，批量响应按请求顺序关联。"""
    started = perf_counter()
    result = None
    error = None
    try:
        result = execute()
        return result
    except Exception as exc:
        error = exc
        raise
    finally:
        # 观测失败不能覆盖 SDK 的响应或原始异常。
        try:
            took_ms = (perf_counter() - started) * 1000
            responses = [result] if isinstance(result, dict) else result or []
            _log_query(scene, requests, responses, took_ms, error)
        except Exception:  # NOCC:broad-except(观测与业务查询隔离)
            logger.warning("[BKBaseQuery] observation failed")


def _resource(debug: bool, safe: bool) -> QuerySyncResource | DebugQuerySyncResource:
    service = api.bk_base
    if safe and not debug:
        return service.safe_query_sync
    return service.debug_query_sync if debug else service.query_sync


def query_sync(
    sql: str,
    *,
    prefer_storage: str | None = None,
    request_timeout: float | None = None,
    debug: bool = False,
    safe: bool = False,
    collect_data: bool = True,
    scene: str = "",
) -> dict:
    """scene 只用于本地观测，未指定存储时由 BKBase 决定路由。"""
    params: dict = {"sql": sql}
    if prefer_storage is not None:
        params["prefer_storage"] = prefer_storage
    if request_timeout is not None:
        params["request_timeout"] = request_timeout

    def execute() -> dict:
        if collect_data:
            return _resource(debug, safe)(**params)
        # 可能含身份值，跳过 SDK 请求记录、SafeQuerySync 的 SQL 日志和链路采集。
        with suppress_instrumentation():
            return _resource(debug, False).request(params)

    return _execute_with_observation(scene, [params], execute)


def query_sync_bulk(requests: list[dict], *, debug: bool = False, safe: bool = False, scene: str = "") -> list[dict]:
    """原样批量提交各条 SQL 及其路由参数，保留 SDK 的返回顺序。"""
    return _execute_with_observation(scene, requests, lambda: _resource(debug, safe).bulk_request(requests))
