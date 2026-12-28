"""只对当前用户有查看权限的风险加载研判上下文。"""

import json
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, field_validator

from apps.permission.handlers.actions import ActionEnum
from core.mcp.base import MCPRequest, check_limit
from services.web.risk.models import Risk, UserType
from services.web.strategy_v2.models import Strategy


class RiskBatchRequest(MCPRequest):
    risk_ids: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]] = Field(
        min_length=1, description="从风险列表取得的一个或多个风险 ID，按首次出现顺序去重。"
    )

    @field_validator("risk_ids")
    @classmethod
    def unique_ids(cls, ids):
        # 上限约束原始请求，重复 ID 也消耗解析资源。响应计数按去重后的 ID 计算。
        check_limit(len(ids), "MCP_RISK_MAX_BATCH_SIZE", 1000)
        return list(dict.fromkeys(ids))


class RiskBatchResponse(BaseModel):
    missing_or_unauthorized_risk_ids: list[str] = Field(description="不存在或无权访问的风险 ID，不区分原因。")
    requested_count: int = Field(description="请求的风险数，按 ID 去重。")
    returned_count: int = Field(description="实际返回的可见风险数。")


def authorized_risks(ids, username, *, load_snapshots):
    queryset = Risk.load_authed_risks(
        ActionEnum.LIST_RISK,
        username,
        local_user_types=[UserType.NOTICE_USER, UserType.OPERATOR, UserType.CONFIRMER],
    )
    # 只有详情读取风险快照，关联事件直接从事件源查询。
    if not load_snapshots:
        queryset = queryset.defer("event_content", "event_data", "event_evidence")
    visible = {risk.risk_id: risk for risk in queryset.filter(risk_id__in=ids)}
    return [visible[key] for key in ids if key in visible], [key for key in ids if key not in visible]


def load_strategies(risks):
    # 已删除策略仍用于裁剪历史快照的隐藏字段和定位事件源，不对外展示其配置。
    return {s.pk: s for s in Strategy._objects.filter(pk__in={r.strategy_id for r in risks})}


def project_event_data(data, strategy, mode, max_field_length, fields=None, *, config_attr="event_data_field_configs"):
    """老策略缺失 is_show 的字段仍可展示，未配置的历史快照字段沿用产品默认。"""
    if mode == "none" or not isinstance(data, dict):
        return {}, []
    hidden = {
        field["field_name"]
        for field in getattr(strategy, config_attr, None) or []
        if field.get("field_name") and not field.get("is_show", True)
    }
    projected, truncated = {}, []
    for key, value in data.items():
        if (mode == "strategy_display" and key in hidden) or (mode == "custom" and key not in (fields or [])):
            continue
        if max_field_length and isinstance(value, (str, list, dict)):
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            if len(text) > max_field_length:
                value = text[:max_field_length]
                truncated.append(key)
        projected[key] = value
    return projected, truncated


def decode_event_evidence(value):
    """事件证据可来自 ES 或风险快照，既有 JSON 文本也有已解析的对象和数组。"""
    if isinstance(value, str) and value.lstrip().startswith(("{", "[")):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            pass
    return value


def project_event_evidence(value, strategy, mode, limit):
    """按证据字段配置裁剪，数组内的截断路径保留行号。custom 仅作用于 event_data。"""
    if mode == "none" or value is None:
        return None, []
    truncated = []

    def project(row, path):
        if isinstance(row, dict):
            projected, names = project_event_data(
                row,
                strategy,
                "all" if mode == "all" else "strategy_display",
                limit,
                config_attr="event_evidence_field_configs",
            )
            truncated.extend(f"{path}.{name}" for name in names)
            return projected
        if isinstance(row, list):
            return [project(item, f"{path}[{i}]") for i, item in enumerate(row)]
        if isinstance(row, str) and limit and len(row) > limit:
            truncated.append(path)
            return row[:limit]
        return row

    return project(value, "event_evidence"), truncated
