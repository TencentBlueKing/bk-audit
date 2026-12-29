"""风险详情、对外查询、导出和工单共用的 Doris 事件查询。"""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.utils.translation import gettext
from rest_framework import serializers

from api.bk_base.constants import StorageType
from apps.exceptions import MetaConfigNotExistException
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from apps.meta.utils.fields import FIELD_TYPE_LONG
from core.constants import OrderTypeChoices
from core.sql.builder.identifiers import IDENTIFIER_PATTERN
from core.sql.constants import Operator
from services.web.bkbase import query as bkbase_query
from services.web.databus.constants import DORIS_EVENT_BKBASE_RT_ID_KEY
from services.web.query.search_data import SearchDataParser
from services.web.query.utils.doris import DorisQuerySQLBuilder
from services.web.risk.constants import (
    ES_SEARCH_ORIGIN_FIELDS,
    IGNORE_SEARCH_ALL_FILTER_FIELDS,
    EventMappingFields,
)
from services.web.risk.handlers.event_ownership import single_risk_condition
from services.web.risk.utils.event_time import event_partition_dates, event_query_bounds

if TYPE_CHECKING:
    from services.web.risk.models import Risk


class RiskEventDorisQueryService:
    """仅接受事件表的顶层字段。SQL 的标识符校验和字符串转义复用日志查询构造器。"""

    field_types = {field.field_name: field.field_type for field in EventMappingFields().fields}

    @staticmethod
    def _get_event_table(namespace: str) -> str:
        table = GlobalMetaConfig.get(
            config_key=DORIS_EVENT_BKBASE_RT_ID_KEY,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=namespace or settings.DEFAULT_NAMESPACE,
        )
        table = table.strip().removesuffix(".doris") if isinstance(table, str) else ""
        if not IDENTIFIER_PATTERN.fullmatch(table):
            raise MetaConfigNotExistException(message=gettext("风险事件 Doris 结果表配置无效。"))
        return table

    @staticmethod
    def _build_condition(name: str, operator: Operator, values: list[str] | list[int]) -> dict:
        return {"field": {"raw_name": name}, "operator": operator, "filters": values}

    @classmethod
    def _build_field_filters(cls, fields: dict[str, Any]) -> list[dict]:
        conditions = []
        for name, value in fields.items():
            if name in IGNORE_SEARCH_ALL_FILTER_FIELDS or (name == "query_string" and value == ""):
                continue
            if name not in cls.field_types or type(value) not in (str, int):
                raise serializers.ValidationError({name: gettext("不支持的事件筛选字段或取值。")})
            # 沿用原查询协议，原值字段中的逗号属于内容，其他字段按逗号分隔多选值。
            values = [str(value)] if name in ES_SEARCH_ORIGIN_FIELDS else [v for v in str(value).split(",") if v]
            if not values:
                raise serializers.ValidationError({name: gettext("事件筛选值不能为空。")})
            if cls.field_types[name] == FIELD_TYPE_LONG:
                try:
                    values = [int(v) for v in values]
                except ValueError as exc:
                    raise serializers.ValidationError({name: gettext("事件筛选值必须是整数。")}) from exc
            conditions.append(cls._build_condition(name, Operator.EQ if len(values) == 1 else Operator.INCLUDE, values))
        return conditions

    @classmethod
    def _build_ordering(cls, sort_list: str) -> list[dict]:
        if not isinstance(sort_list, str):
            raise serializers.ValidationError({"sort_list": gettext("排序参数必须是逗号分隔的字段名。")})
        order = {}
        for item in sort_list.split(","):
            if not item:
                continue
            field = item.removeprefix("-")
            if field != "dtEventTimeStamp" and field not in cls.field_types:
                raise serializers.ValidationError({"sort_list": gettext("不支持的事件排序字段。")})
            order[field] = OrderTypeChoices.DESC if item.startswith("-") else OrderTypeChoices.ASC
        # 同毫秒事件用 ID 打破并列，保证分页和工单取最近事件时顺序一致。
        order.setdefault("dtEventTimeStamp", OrderTypeChoices.DESC)
        order.setdefault("event_id", order["dtEventTimeStamp"])
        return [{"order_field": name, "order_type": direction} for name, direction in order.items()]

    @classmethod
    def _build_time_filters(cls, start_ms: int, stop_ms: int) -> list[dict]:
        # 分区条件包含两端。排他上界落在午夜时，不应扫描下一天。
        start_date, end_date = event_partition_dates(start_ms, stop_ms - 1)
        return [
            cls._build_condition("thedate", Operator.GTE, [start_date]),
            cls._build_condition("thedate", Operator.LTE, [end_date]),
            cls._build_condition("dtEventTimeStamp", Operator.GTE, [start_ms]),
            cls._build_condition("dtEventTimeStamp", Operator.LT, [stop_ms]),
        ]

    @staticmethod
    def normalize_rows(rows: list[dict]) -> None:
        """原地还原列名与嵌套对象，单查和批量查询在各自入口执行脱敏。"""
        for row in rows:
            if "dteventtimestamp" in row:
                row["dtEventTimeStamp"] = row.pop("dteventtimestamp")
            # 在嵌套字段脱敏前统一对象类型，非法 JSON 不能作为未遮罩的原文返回。
            if "event_data" in row:
                value = row["event_data"]
                if isinstance(value, str):
                    try:
                        value = json.loads(value)
                    except ValueError:
                        value = None
                row["event_data"] = value if isinstance(value, dict) else {}

    @classmethod
    def build_query(
        cls, table: str, start_ms: int, stop_ms: int, page: int, page_size: int, filters: list[dict], order: list[dict]
    ) -> DorisQuerySQLBuilder:
        """单风险和 MCP 批量查询按同一半开窗口生成时间和分区条件。"""
        conditions = cls._build_time_filters(start_ms, stop_ms) + filters
        return DorisQuerySQLBuilder(table, conditions, order, page, page_size)

    @classmethod
    def search(
        cls,
        namespace: str,
        start_time: str,
        end_time: str,
        page: int,
        page_size: int,
        *,
        include_end_time: bool | str = True,
        sort_list: str = "",
        risk: Risk | None = None,
        **fields: Any,
    ) -> dict:
        """调用方负责风险授权和限定事件标识，传入 risk 时限定时间范围并隔离其他场景。"""
        start_ms, stop_ms = event_query_bounds(start_time, end_time, include_end_time, risk)
        filters = cls._build_field_filters(fields)
        order = cls._build_ordering(sort_list)
        if start_ms >= stop_ms:
            return {"page": page, "num_pages": 0, "total": 0, "results": []}

        builder = cls.build_query(cls._get_event_table(namespace), start_ms, stop_ms, page, page_size, filters, order)
        if risk is not None:
            condition = single_risk_condition(risk, start_ms, stop_ms)
            if condition is not None:
                builder.query = builder.query.where(condition)
        data_response, count_response = bkbase_query.query_sync_bulk(
            [
                {"sql": sql, "prefer_storage": StorageType.DORIS.value}
                for sql in (builder.build_data_sql(), builder.build_count_sql())
            ],
            scene="risk_event_detail",
        )
        counts = count_response.get("list") or []
        total = int(counts[0]["count"]) if counts else 0
        rows = data_response.get("list") or []
        cls.normalize_rows(rows)
        results = SearchDataParser().parse_data(rows)
        return {"page": page, "num_pages": (total + page_size - 1) // page_size, "total": total, "results": results}
