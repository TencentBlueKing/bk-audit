# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on
an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Iterable, List, Optional, Tuple

from blueapps.utils.logger import logger
from django.core.cache import cache

from apps.notice.template_variables import (
    EVENT_FIELD_IDENTIFIER_PATTERN,
    EVENT_FIELD_IDENTIFIER_RE,
    build_event_variable_token,
)
from core.observability import submit_with_observation_context
from core.sql.constants import FieldType
from services.web.risk.constants import (
    AGGREGATION_FUNCTION_TO_SQL_TYPE,
    EVENT_BASIC_COLUMN_MAP,
    EVENT_BASIC_FIELD_TYPE_MAP,
    EVENT_QUERY_FAILED,
    AggregationFunction,
)

NOTICE_AGG_NAMESPACE = "notice_agg"
SOURCE_EVENT = "event"
SOURCE_EVENT_DATA = "event_data"
SOURCE_EVENT_EVIDENCE = "event_evidence"
NON_AGGREGATABLE_EVENT_FIELDS = {"event_data", "event_evidence"}
_VARIABLE_EXPR_RE = re.compile(r"\{\{\s*(.*?)\s*\}\}", re.S)
_FUNC_PATTERN = "|".join(re.escape(item) for item in AggregationFunction.values)
_AGGREGATE_IDENT_RE = re.compile(
    r"^(?P<func>" + _FUNC_PATTERN + r")\(\s*event\.(?P<field>" + EVENT_FIELD_IDENTIFIER_PATTERN + r")\s*\)$"
)
_AGGREGATE_BRACKET_RE = re.compile(
    r"^(?P<func>" + _FUNC_PATTERN + r")\(\s*event_data\[\s*['\"](?P<field>[^'\"]+)['\"]\s*\]\s*\)$"
)
_EVENT_DATA_BRACKET_TOKEN_RE = re.compile(r"^event_data\[\s*['\"]([^'\"]+)['\"]\s*\]$")
AGGREGATE_SAMPLE_VALUES = {
    AggregationFunction.SUM: "10",
    AggregationFunction.AVG: "5",
    AggregationFunction.MAX: "9",
    AggregationFunction.MIN: "1",
    AggregationFunction.COUNT: "3",
    AggregationFunction.COUNT_DISTINCT: "2",
    AggregationFunction.LATEST: "bob",
    AggregationFunction.FIRST: "alice",
    AggregationFunction.LIST: "alice,bob,alice",
    AggregationFunction.LIST_DISTINCT: "alice,bob",
}
NOTICE_EVENT_COLUMN_FIELDS = {
    field_name: (column_name, FieldType(EVENT_BASIC_FIELD_TYPE_MAP[field_name]))
    for field_name, column_name in EVENT_BASIC_COLUMN_MAP.items()
}
NOTICE_EVENT_COLUMN_FIELDS["strategy_rule_id"] = ("strategy_rule_id", FieldType.LONG)
NOTICE_EVENT_AGG_CACHE_PREFIX = "notice:event_agg"
NOTICE_EVENT_AGG_CACHE_TTL = 300
NOTICE_EVENT_AGG_MAX_WORKERS = 10


def build_event_aggregate_token(function_name: str, field_name: str, source: Optional[str] = None) -> str:
    """生成事件聚合变量写法：显式 event_data 来源保留括号形式。"""
    if source == SOURCE_EVENT_DATA:
        return f"{function_name}(event_data[{json.dumps(field_name, ensure_ascii=False)}])"
    return f"{function_name}({build_event_variable_token(field_name)})"


def parse_event_aggregate_token(token: str) -> Optional[Tuple[str, str, str]]:
    """解析聚合表达式，返回 (函数名, 字段名, 来源)。"""
    text = (token or "").strip()
    ident_match = _AGGREGATE_IDENT_RE.match(text)
    if ident_match:
        field_name = ident_match.group("field")
        if field_name in NON_AGGREGATABLE_EVENT_FIELDS:
            return None
        return ident_match.group("func"), field_name, SOURCE_EVENT
    bracket_match = _AGGREGATE_BRACKET_RE.match(text)
    if bracket_match:
        return bracket_match.group("func"), bracket_match.group("field"), SOURCE_EVENT_DATA
    return None


def parse_aggregatable_event_field_token(token: str) -> Optional[str]:
    """从单值事件变量中取出可聚合字段名。"""
    if token.startswith("event."):
        field_name = token[len("event.") :]
        if EVENT_FIELD_IDENTIFIER_RE.match(field_name) and field_name not in NON_AGGREGATABLE_EVENT_FIELDS:
            return field_name
        return None
    match = _EVENT_DATA_BRACKET_TOKEN_RE.match(token or "")
    if match:
        return match.group(1)
    return None


def aggregate_context_key(function_name: str, field_name: str, source: str = SOURCE_EVENT) -> str:
    """把聚合表达式映射为渲染上下文中的安全属性名。"""
    canonical = build_event_aggregate_token(function_name, field_name, source=source)
    digest = hashlib.md5(canonical.encode("utf-8")).hexdigest()[:12]
    return f"{function_name}_{digest}"


def extract_event_aggregate_tokens(text: str) -> List[str]:
    """从模板文本中提取规范化后的事件聚合表达式。"""
    tokens: List[str] = []
    for match in _VARIABLE_EXPR_RE.finditer(text or ""):
        expression = match.group(1).strip()
        token = expression.split("|", 1)[0].strip()
        parsed = parse_event_aggregate_token(token)
        if not parsed:
            continue
        canonical = build_event_aggregate_token(*parsed)
        if canonical not in tokens:
            tokens.append(canonical)
    return tokens


def collect_event_aggregate_tokens(*texts: Optional[str]) -> List[str]:
    tokens: List[str] = []
    for text in texts:
        for token in extract_event_aggregate_tokens(text or ""):
            if token not in tokens:
                tokens.append(token)
    return tokens


def _format_aggregate_value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def _parse_json_object(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            value = {}
    if isinstance(value, list):
        value = value[0] if value else {}
    return value if isinstance(value, dict) else {}


def _strategy_field_names(strategy, config_key: str) -> set:
    names = set()
    fields = getattr(strategy, config_key, None) if strategy is not None else None
    for field in fields or []:
        if isinstance(field, dict) and isinstance(field.get("field_name"), str) and field.get("field_name").strip():
            names.add(field["field_name"].strip())
    return names


def _strategy_event_field_types(strategy) -> Dict[str, Dict[str, str]]:
    """汇总策略中已配置的事件字段类型，供聚合函数兼容性校验使用。"""
    types = {SOURCE_EVENT_DATA: {}, SOURCE_EVENT_EVIDENCE: {}}
    if strategy is None:
        return types

    configs = strategy.get("configs") if isinstance(strategy, dict) else getattr(strategy, "configs", None)
    select_types = {}
    if isinstance(configs, dict):
        for field in configs.get("select") or []:
            if not isinstance(field, dict) or not field.get("field_type"):
                continue
            for key in ("field_name", "display_name"):
                name = field.get(key)
                if isinstance(name, str) and name.strip():
                    select_types[name.strip()] = field["field_type"]

    for source, config_key in (
        (SOURCE_EVENT_DATA, "event_data_field_configs"),
        (SOURCE_EVENT_EVIDENCE, "event_evidence_field_configs"),
    ):
        fields = strategy.get(config_key) if isinstance(strategy, dict) else getattr(strategy, config_key, None)
        for field in fields or []:
            if not isinstance(field, dict):
                continue
            field_type = field.get("field_type")
            if not field_type:
                field_type = select_types.get(field.get("field_name")) or select_types.get(field.get("display_name"))
            if not field_type:
                continue
            for key in ("field_name", "display_name"):
                name = field.get(key)
                if isinstance(name, str) and name.strip():
                    types[source][name.strip()] = field_type
    return types


def _normalize_event_field_type(field_type) -> str:
    if field_type is None:
        return FieldType.STRING.value
    if hasattr(field_type, "value"):
        field_type = field_type.value
    normalized = str(field_type).strip().lower()
    return normalized or FieldType.STRING.value


def _resolve_event_field_type(
    field_name: str,
    declared_source: str,
    strategy=None,
    risk=None,
) -> str:
    if risk is not None:
        strategy = strategy or getattr(risk, "strategy", None)
        source = _resolve_event_field_source(risk, field_name, declared_source)
    elif declared_source == SOURCE_EVENT:
        if field_name in NOTICE_EVENT_COLUMN_FIELDS:
            source = SOURCE_EVENT
        else:
            types = _strategy_event_field_types(strategy)
            if field_name in types[SOURCE_EVENT_DATA]:
                source = SOURCE_EVENT_DATA
            elif field_name in types[SOURCE_EVENT_EVIDENCE]:
                source = SOURCE_EVENT_EVIDENCE
            else:
                source = SOURCE_EVENT_DATA
    else:
        source = declared_source

    if source == SOURCE_EVENT:
        column = NOTICE_EVENT_COLUMN_FIELDS.get(field_name)
        if column is not None:
            return _normalize_event_field_type(column[1])

    field_type = _strategy_event_field_types(strategy).get(source, {}).get(field_name)
    return _normalize_event_field_type(field_type)


def validate_event_aggregate_types(tokens: Iterable[str], strategy=None, risk=None) -> List[str]:
    """校验聚合函数与字段类型是否兼容；无策略/风险上下文时仅校验已知基础事件字段。"""
    errors = []
    for token in tokens:
        parsed = parse_event_aggregate_token(token)
        if not parsed:
            continue
        function_name, field_name, declared_source = parsed
        if (
            strategy is None
            and risk is None
            and not (declared_source == SOURCE_EVENT and field_name in NOTICE_EVENT_COLUMN_FIELDS)
        ):
            continue
        field_type = _resolve_event_field_type(field_name, declared_source, strategy=strategy, risk=risk)
        supported_types = {
            _normalize_event_field_type(item) for item in AggregationFunction.get_supported_field_types(function_name)
        }
        if supported_types and field_type not in supported_types:
            errors.append(f"聚合变量 {token} 的字段类型 {field_type} 不支持 {function_name} 函数")
    return errors


def _resolve_event_field_source(risk, field_name: str, declared_source: str) -> str:
    """确定聚合字段来源：括号写法固定钻 event_data，点号写法再区分基础列、扩展数据和证据。"""
    if declared_source == SOURCE_EVENT_DATA:
        return SOURCE_EVENT_DATA
    if field_name in NOTICE_EVENT_COLUMN_FIELDS:
        return SOURCE_EVENT
    strategy = getattr(risk, "strategy", None)
    data_fields = _strategy_field_names(strategy, "event_data_field_configs")
    evidence_fields = _strategy_field_names(strategy, "event_evidence_field_configs")
    if field_name in data_fields:
        return SOURCE_EVENT_DATA
    if field_name in evidence_fields:
        return SOURCE_EVENT_EVIDENCE
    if field_name in _parse_json_object(getattr(risk, "event_data", None)):
        return SOURCE_EVENT_DATA
    if field_name in _parse_json_object(getattr(risk, "event_evidence", None)):
        return SOURCE_EVENT_EVIDENCE
    return SOURCE_EVENT_DATA


def _event_agg_timestamp(value) -> str:
    if not value:
        return "none"
    try:
        return str(int(value.timestamp() * 1000))
    except (AttributeError, OSError, OverflowError, TypeError, ValueError):
        return str(value)


def _event_agg_watermark(risk) -> str:
    """用风险事件时间窗和策略更新时间作为缓存版本，窗口或策略配置变化后自动失效。"""
    strategy = getattr(risk, "strategy", None)
    return "{}:{}:{}".format(
        _event_agg_timestamp(getattr(risk, "event_time", None)),
        _event_agg_timestamp(getattr(risk, "event_end_time", None)),
        _event_agg_timestamp(getattr(strategy, "updated_at", None) if strategy is not None else None),
    )


def _event_agg_cache_key(risk_id: str, watermark: str, token: str) -> str:
    digest = hashlib.md5(token.encode("utf-8")).hexdigest()
    return "{}:{}:{}:{}".format(NOTICE_EVENT_AGG_CACHE_PREFIX, risk_id, watermark, digest)


def _get_cached_event_aggregate(risk_id: str, watermark: str, token: str) -> Optional[str]:
    try:
        cached = cache.get(_event_agg_cache_key(risk_id, watermark, token))
    except Exception:  # NOCC:broad-except(缓存读取失败时回源查询，不影响渲染)
        logger.exception("[NoticeEventAgg] cache get failed risk_id=%s token=%s", risk_id, token)
        return None
    return cached if isinstance(cached, str) else None


def _set_cached_event_aggregate(risk_id: str, watermark: str, token: str, value: str) -> None:
    try:
        cache.set(_event_agg_cache_key(risk_id, watermark, token), value, timeout=NOTICE_EVENT_AGG_CACHE_TTL)
    except Exception:  # NOCC:broad-except(缓存写入失败不影响本次渲染结果)
        logger.exception("[NoticeEventAgg] cache set failed risk_id=%s token=%s", risk_id, token)


def _query_one_event_aggregate(risk, provider, function_name: str, field_name: str, declared_source: str) -> str:
    """查询单个聚合表达式，失败时抛出异常。"""
    source = _resolve_event_field_source(risk, field_name, declared_source)
    failed_token = str(EVENT_QUERY_FAILED)
    token = build_event_aggregate_token(function_name, field_name, declared_source)
    try:
        if source == SOURCE_EVENT_DATA and field_name not in NOTICE_EVENT_COLUMN_FIELDS:
            result = provider.get(function=function_name, field_name=field_name)
        elif source == SOURCE_EVENT_DATA:
            # 括号写法即使与基础列同名，也按 event_data 下钻。
            result = _query_notice_event_aggregate(risk, function_name, field_name, SOURCE_EVENT_DATA)
        elif source == SOURCE_EVENT_EVIDENCE:
            result = _query_notice_event_aggregate(risk, function_name, field_name, SOURCE_EVENT_EVIDENCE)
        else:
            result = _query_notice_event_aggregate(risk, function_name, field_name, SOURCE_EVENT)
    except RuntimeError:
        raise
    except Exception as error:  # NOCC:broad-except(事件聚合查询失败需阻断发送)
        raise RuntimeError(f"事件聚合查询失败: {token}") from error
    if result == EVENT_QUERY_FAILED or str(result) == failed_token:
        raise RuntimeError(f"事件聚合查询失败: {token}")
    return _format_aggregate_value(result)


def _query_notice_event_aggregate(risk, function_name: str, field_name: str, source: str):
    """按基础列或 JSON 字段查询聚合结果。"""
    from services.web.bkbase import query as bkbase_query
    from services.web.risk.handlers.event_provider_sql import (
        EventFieldConfig,
        RiskEventAggregateSqlBuilder,
    )
    from services.web.risk.report.providers import _call_with_provider_retry

    builder = RiskEventAggregateSqlBuilder(risk)
    sql_aggregate = AGGREGATION_FUNCTION_TO_SQL_TYPE.get(function_name)
    if source == SOURCE_EVENT:
        column_name, field_type = NOTICE_EVENT_COLUMN_FIELDS[field_name]
        field_config = EventFieldConfig(
            raw_name=column_name,
            display_name=field_name,
            field_type=field_type,
            aggregate=sql_aggregate,
        )
    else:
        json_column = "event_evidence" if source == SOURCE_EVENT_EVIDENCE else "event_data"
        resolved_type = _resolve_event_field_type(
            field_name,
            source,
            strategy=getattr(risk, "strategy", None),
            risk=risk,
        )
        try:
            field_type = FieldType(resolved_type)
        except ValueError:
            field_type = FieldType.STRING
        field_config = EventFieldConfig(
            raw_name=json_column,
            display_name=field_name,
            field_type=field_type,
            keys=[field_name],
            aggregate=sql_aggregate,
        )
    if function_name == AggregationFunction.FIRST:
        sql = builder.build_first_sql([field_config])
    elif function_name == AggregationFunction.LATEST:
        sql = builder.build_latest_sql([field_config])
    elif sql_aggregate:
        sql = builder.build_aggregate_sql([field_config])
    else:
        sql = None
    if not sql:
        raise RuntimeError(f"事件聚合查询失败: {build_event_aggregate_token(function_name, field_name, source)}")
    result = _call_with_provider_retry(bkbase_query.query_sync, sql=sql)
    data_list = (result or {}).get("list", [])
    if not data_list:
        return None
    return data_list[0].get(field_name)


def resolve_event_aggregate_values(tokens: Iterable[str], risk_id: Optional[str] = None) -> Dict[str, str]:
    """计算聚合结果。无 risk_id 时返回样例值；查询失败时抛出异常，禁止回退样例。"""
    values: Dict[str, str] = {}
    parsed_tokens = []
    for token in tokens:
        parsed = parse_event_aggregate_token(token)
        if parsed:
            parsed_tokens.append(parsed)
    if not parsed_tokens:
        return values
    if not risk_id:
        for function_name, field_name, source in parsed_tokens:
            values[aggregate_context_key(function_name, field_name, source)] = AGGREGATE_SAMPLE_VALUES.get(
                function_name, ""
            )
        return values

    from services.web.risk.models import Risk
    from services.web.risk.report.providers import EventProvider

    risk = Risk.objects.select_related("strategy").filter(risk_id=risk_id).first()
    if risk is None:
        raise RuntimeError("事件聚合查询失败: 风险不存在")
    type_errors = validate_event_aggregate_types(
        [build_event_aggregate_token(*item) for item in parsed_tokens],
        strategy=getattr(risk, "strategy", None),
        risk=risk,
    )
    if type_errors:
        raise RuntimeError("；".join(type_errors))
    provider = EventProvider(str(risk_id))
    provider._risk = risk
    watermark = _event_agg_watermark(risk)
    pending = []
    for function_name, field_name, declared_source in parsed_tokens:
        context_key = aggregate_context_key(function_name, field_name, declared_source)
        token = build_event_aggregate_token(function_name, field_name, declared_source)
        cached = _get_cached_event_aggregate(str(risk_id), watermark, token)
        if cached is not None:
            values[context_key] = cached
            continue
        pending.append((context_key, token, function_name, field_name, declared_source))

    def _run_pending(item):
        context_key, token, function_name, field_name, declared_source = item
        value = _query_one_event_aggregate(risk, provider, function_name, field_name, declared_source)
        _set_cached_event_aggregate(str(risk_id), watermark, token, value)
        return context_key, value

    if len(pending) == 1:
        context_key, value = _run_pending(pending[0])
        values[context_key] = value
    elif pending:
        worker_count = min(NOTICE_EVENT_AGG_MAX_WORKERS, len(pending))
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = [submit_with_observation_context(executor, _run_pending, item) for item in pending]
            for future in as_completed(futures):
                context_key, value = future.result()
                values[context_key] = value
    return values


def rewrite_event_aggregate_expressions(text: str) -> str:
    """把聚合函数调用改写成预计算结果变量，避免 Jinja 把 event.field 求成快照值。"""

    def _replace(match):
        expression = match.group(1)
        token, separator, filters = expression.partition("|")
        parsed = parse_event_aggregate_token(token.strip())
        if not parsed:
            return match.group(0)
        replacement = f"{NOTICE_AGG_NAMESPACE}.{aggregate_context_key(*parsed)}"
        if separator:
            return "{{ " + replacement + " |" + filters + " }}"
        return "{{ " + replacement + " }}"

    return _VARIABLE_EXPR_RE.sub(_replace, text or "")


def apply_event_aggregations(
    title: Optional[str],
    body: Optional[str],
    context: Optional[dict],
    risk_id: Optional[str] = None,
) -> Tuple[str, str, dict]:
    """解析模板中的聚合表达式，写入渲染上下文并改写模板。"""
    title = title or ""
    body = body or ""
    render_context = dict(context or {})
    tokens = collect_event_aggregate_tokens(title, body)
    if not tokens:
        return title, body, render_context
    render_context[NOTICE_AGG_NAMESPACE] = resolve_event_aggregate_values(tokens, risk_id=risk_id)
    return rewrite_event_aggregate_expressions(title), rewrite_event_aggregate_expressions(body), render_context


def is_aggregatable_event_token(token: str) -> bool:
    """判断变量是否可作为聚合字段。"""
    return parse_aggregatable_event_field_token(token) is not None
