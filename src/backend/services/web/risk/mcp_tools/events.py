"""在服务端指定的Doris 事件表中按风险配对查询，按桶独立分页。"""

from collections import defaultdict
from datetime import datetime
from typing import Annotated, Any, Literal

from django.db.models import Q
from django.utils import timezone
from pydantic import BaseModel, Field, StringConstraints, model_validator
from rest_framework.settings import api_settings

from api.bk_base.constants import StorageType
from core.mcp.base import check_limit
from core.utils.time import ceil_to_second
from services.web.bkbase import query as bkbase_query
from services.web.query.search_data import SearchDataParser
from services.web.query.utils.es_search import reject_es_target_fields
from services.web.risk.constants import EventMappingFields, RiskStatus
from services.web.risk.handlers.event_query import RiskEventDorisQueryService
from services.web.risk.mcp_tools.base import (
    RiskBatchRequest,
    RiskBatchResponse,
    decode_event_evidence,
    load_strategies,
    project_event_data,
    project_event_evidence,
)
from services.web.risk.mcp_tools.exceptions import RiskQueryFailed
from services.web.risk.models import Risk
from services.web.risk.serializers import ListEventResponseSerializer

_RISKS_PER_BATCH = 50
_EVENT_FIELDS = [field.field_name for field in EventMappingFields().fields] + ["dtEventTimeStamp"]


class ListRiskEventsRequest(RiskBatchRequest):
    start_time: datetime | None = Field(None, description="事件时间起点，不早于各风险首次事件时间。")
    end_time: datetime | None = Field(None, description="事件时间终点，不晚于各风险末次事件时间，回显向上取整到秒。")
    page: int = Field(1, strict=True, ge=1, description="各风险独立分页，从 1 开始。")
    page_size: int = Field(20, strict=True, ge=1, description="单条风险每页事件数。")
    per_risk_limit: int | None = Field(None, strict=True, ge=0, description="批量时每条风险每页事件数，省略或 0 沿用 page_size。")
    event_data_mode: Literal["strategy_display", "all", "custom"] = Field(
        "strategy_display", description="默认仅展示策略可见字段，custom 时通过 event_data_fields 指定字段。"
    )
    event_data_fields: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]] | None = Field(
        None, description="custom 模式的事件数据字段名，例如 [ip,port]。"
    )
    max_field_length: int = Field(2000, strict=True, ge=0, description="单字段字符数上限，0 不截断。")

    @model_validator(mode="before")
    @classmethod
    def reject_target(cls, data):
        reject_es_target_fields(data)
        return data

    @model_validator(mode="after")
    def validate_options(self):
        if (self.event_data_mode == "custom") != bool(self.event_data_fields):
            raise ValueError("只有 custom 模式需要指定非空字段列表")
        for key in ("start_time", "end_time"):
            value = getattr(self, key)
            if value and timezone.is_naive(value):
                setattr(self, key, timezone.make_aware(value, timezone.get_default_timezone()))
        if self.start_time and self.end_time and self.start_time > self.end_time:
            raise ValueError("查询起点晚于终点")
        check_limit(self.page_size, "MCP_RISK_MAX_PAGE_SIZE")
        check_limit(self.per_risk_limit or 0, "MCP_RISK_MAX_PAGE_SIZE")
        check_limit(self.page * self.size, "MCP_RISK_MAX_EVENT_WINDOW", 10000)
        check_limit(len(self.risk_ids) * self.page * self.size, "MCP_RISK_MAX_TOTAL_EVENT_WINDOW", 50000)
        return self

    @property
    def size(self):
        return (self.per_risk_limit or self.page_size) if len(self.risk_ids) > 1 else self.page_size


class RiskEvent(BaseModel):
    event_id: str | None = None
    event_time: str
    raw_event_id: str
    strategy_id: int
    strategy_rule_id: int | None = None
    event_source: str | None = None
    event_type: str | list[str] | None = None
    operator: str | list[str] | None = None
    event_content: str | None = None
    event_data: dict[str, Any]
    event_evidence: Any = None
    truncated_fields: list[str]


class RiskEvents(BaseModel):
    risk_id: str
    total: int
    page: int
    num_pages: int
    event_time: str
    event_end_time: str
    events: list[RiskEvent]


class ListRiskEventsResponse(RiskBatchResponse):
    results: list[RiskEvents]


def _time(value):
    return timezone.localtime(value, timezone.get_default_timezone()).strftime(api_settings.DATETIME_FORMAT)


def _millis(value):
    return int(value.timestamp()) * 1000 + value.microsecond // 1000


def _window_end(first, last, status, upper):
    """缺末次时间时与列表反查一致，关单不延展到同键新风险。"""
    if last is not None:
        return last
    return first if status == RiskStatus.CLOSED else upper


def _overlaps(windows):
    """检查同一二元组下的其他风险。只读取归属边界，不返回其他风险的信息。"""
    pairs = defaultdict(list)
    for key, (risk, start, end) in windows.items():
        pairs[risk.strategy_id, risk.raw_event_id].append((key, risk, start, end))
    predicate = Q()
    for strategy_id, raw_event_id in pairs:
        predicate |= Q(strategy_id=strategy_id, raw_event_id=raw_event_id)
    lower = min(w[1] for w in windows.values())
    upper = max(w[2] for w in windows.values())
    # 软删风险的事件仍可能在事件表中。每批只查一次，避免按风险逐条回查。
    candidates = (
        Risk._objects.filter(
            predicate,
            Q(event_end_time__gte=lower)
            | (Q(event_end_time__isnull=True) & (~Q(status=RiskStatus.CLOSED) | Q(event_time__gte=lower))),
            event_time__lte=upper,
        )
        .order_by()
        .values_list(
            "risk_id", "strategy_id", "raw_event_id", "strategy_rule_id", "event_time", "event_end_time", "status"
        )
    )
    overlaps = defaultdict(set)
    for pk, strategy, raw_id, rule, first, last, status in candidates.iterator():
        last = _window_end(first, last, status, upper)
        for key, risk, start, end in pairs[strategy, raw_id]:
            if pk == risk.pk or first > end or last < start:
                continue
            # 只有两单有不同的明确规则，才能用事件上的规则 ID 区分。历史无规则事件仍须排除。
            different_rules = bool(rule and risk.strategy_rule_id and rule != risk.strategy_rule_id)
            overlaps[key].add((_millis(max(start, first)), _millis(min(end, last)), different_rules))
    return overlaps


def _validate_hit(source, risk, start, end, overlaps):
    try:
        timestamp = int(source["dtEventTimeStamp"])
    except (TypeError, ValueError) as exc:
        raise RiskQueryFailed() from exc
    rule = source.get("strategy_rule_id")
    if (
        str(source["strategy_id"]) != str(risk.strategy_id)
        or source["raw_event_id"] != risk.raw_event_id
        or not _millis(start) <= timestamp <= _millis(end)
        or (rule is not None and str(rule) != str(risk.strategy_rule_id))
        or any(
            first <= timestamp <= last and (not different_rules or rule is None)
            for first, last, different_rules in overlaps
        )
    ):
        raise RiskQueryFailed()


def _bucket_sql(table, key, risk, start, end, overlaps, params):
    # 同一策略和原始事件 ID 关单后可再次建单。保持精确归属，只允许明确匹配或无规则的历史事件。
    service = RiskEventDorisQueryService
    filters = service._build_field_filters({"strategy_id": risk.strategy_id, "raw_event_id": risk.raw_event_id})
    builder = service.build_query(
        table, _millis(start), _millis(end) + 1, params.page, params.size, filters, service._build_ordering("")
    )
    rule = builder.get_pypika_field("strategy_rule_id")
    timestamp = builder.get_pypika_field("dtEventTimeStamp")
    allowed = rule.isnull()
    if risk.strategy_rule_id:
        allowed |= rule == risk.strategy_rule_id
    for first, last, different_rules in sorted(overlaps):
        ambiguous = (timestamp >= first) & (timestamp < last + 1)
        if different_rules:
            ambiguous &= rule.isnull()
        allowed &= ~ambiguous
    builder.query = builder.query.where(allowed)
    # 桶编号来自服务端枚举。先独立排序分页，再合并，避免不同风险挤占彼此的页大小。
    return (
        f"SELECT {int(key)} AS risk_bucket, e.* FROM ({builder.build_data_sql()}) e",
        f"SELECT {int(key)} AS risk_bucket, c.* FROM ({builder.build_count_sql()}) c",
    )


def _fetch_batch(windows, strategies, params):
    overlaps = _overlaps(windows)
    tables = {}
    queries = []
    for key, (risk, start, end) in windows.items():
        namespace = strategies[risk.strategy_id].namespace
        if namespace not in tables:
            tables[namespace] = RiskEventDorisQueryService._get_event_table(namespace)
        queries.append(_bucket_sql(tables[namespace], key, risk, start, end, overlaps[key], params))
    data_sql, count_sql = (" UNION ALL ".join(parts) for parts in zip(*queries))
    data_sql += " ORDER BY risk_bucket, dtEventTimeStamp DESC, event_id DESC"
    data, counts = bkbase_query.query_sync_bulk(
        [{"sql": sql, "prefer_storage": StorageType.DORIS.value} for sql in (data_sql, count_sql)],
        scene="risk_event_mcp_batch",
    )
    events = {key: [] for key in windows}
    try:
        totals = {str(row["risk_bucket"]): int(row["count"]) for row in counts["list"]}
        if totals.keys() != windows.keys() or len(counts["list"]) != len(windows):
            raise RiskQueryFailed()
        rows = [dict(row) for row in data["list"]]
        RiskEventDorisQueryService.normalize_rows(rows)
        for source in rows:
            key = str(source.pop("risk_bucket"))
            risk, start, end = windows[key]
            _validate_hit(source, risk, start, end, overlaps[key])
            if "event_evidence" in source:
                source["event_evidence"] = decode_event_evidence(source["event_evidence"])
            events[key].append(source)
    except (KeyError, TypeError, ValueError) as exc:
        raise RiskQueryFailed() from exc
    return totals, events


def _project_event(hit, strategy, params):
    event = {key: hit[key] for key in _EVENT_FIELDS if key in hit and key != "dtEventTimeStamp"}
    limit = params.max_field_length
    event["event_data"], truncated = project_event_data(
        hit.get("event_data"), strategy, params.event_data_mode, limit, params.event_data_fields
    )
    paths = [f"event_data.{key}" for key in truncated]
    if "event_evidence" in event:
        event["event_evidence"], keys = project_event_evidence(
            event["event_evidence"], strategy, params.event_data_mode, limit
        )
        paths.extend(keys)
    if limit and isinstance(event.get("event_content"), str) and len(event["event_content"]) > limit:
        event["event_content"] = event["event_content"][:limit]
        paths.append("event_content")
    event["truncated_fields"] = paths
    return event


def list_risk_events(params, risks):
    if not risks:
        return {"results": []}
    now = timezone.now()
    windows, results = {}, []
    for index, risk in enumerate(risks):
        # 同一策略和原始事件 ID 关单后可再次建单。查询严格使用本单毫秒边界。
        start = max(risk.event_time, params.start_time) if params.start_time else risk.event_time
        end = _window_end(risk.event_time, risk.event_end_time, risk.status, now)
        if params.end_time:
            end = min(end, params.end_time)
        results.append(
            {
                "risk_id": risk.risk_id,
                "event_time": _time(start),
                "event_end_time": _time(ceil_to_second(end)),
                "total": 0,
                "page": params.page,
                "num_pages": 0,
                "events": [],
            }
        )
        if start <= end:
            windows[str(index)] = (risk, start, end)
    strategies = load_strategies(risks)
    # 分批限制单次 UNION ALL 的分支数，空时间窗或不可见对象不触发检索。
    keys = list(windows)
    parser = SearchDataParser()
    validator = ListEventResponseSerializer()
    for index in range(0, len(keys), _RISKS_PER_BATCH):
        batch = {key: windows[key] for key in keys[index : index + _RISKS_PER_BATCH]}
        totals, records = _fetch_batch(batch, strategies, params)
        hits = [hit for rows in records.values() for hit in rows]
        parsed = iter(validator.validate_results(parser.parse_data(hits))) if hits else iter(())
        for key, (risk, _, _) in batch.items():
            total = totals[key]
            result = results[int(key)]
            result.update(total=total, num_pages=(total + params.size - 1) // params.size)
            for _ in records[key]:
                hit = next(parsed)
                result["events"].append(_project_event(hit, strategies.get(risk.strategy_id), params))
    return {"results": results}
