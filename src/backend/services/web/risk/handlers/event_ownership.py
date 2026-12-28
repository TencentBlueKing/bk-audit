"""按已授权风险查询事件时，利用主库确定同键风险能否区分。"""
from collections import defaultdict
from datetime import datetime

from django.db.models import Q
from pypika import Field
from pypika.terms import Criterion

from services.web.risk.constants import RiskStatus
from services.web.risk.models import Risk
from services.web.risk.utils.event_time import event_millis, window_end

# 重叠首毫秒、末毫秒（均含）、是否有不同的明确规则。
Overlap = tuple[int, int, bool]


def find_overlaps(windows: dict[str, tuple[Risk, datetime, datetime]]) -> dict[str, set[Overlap]]:
    """检查同一二元组下的其他风险。只读取归属边界，不返回其他风险的信息。"""
    pairs = defaultdict(list)
    for key, (risk, start, end) in windows.items():
        pairs[risk.strategy_id, risk.raw_event_id].append((key, risk, start, end))
    predicate = Q()
    for strategy_id, raw_event_id in pairs:
        predicate |= Q(strategy_id=strategy_id, raw_event_id=raw_event_id)
    lower = min(start for _, start, _ in windows.values())
    upper = max(end for _, _, end in windows.values())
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
        last = window_end(first, last, status, upper)
        for key, risk, start, end in pairs[strategy, raw_id]:
            if pk == risk.pk or first > end or last < start:
                continue
            # 只有两单有不同的明确规则，才能用事件上的规则 ID 区分。历史无规则事件仍须排除。
            different_rules = bool(rule and risk.strategy_rule_id and rule != risk.strategy_rule_id)
            overlaps[key].add((event_millis(max(start, first)), event_millis(min(end, last)), different_rules))
    return overlaps


def ownership_condition(risk: Risk, overlaps: set[Overlap]) -> Criterion:
    """只允许本规则或无规则的历史事件。重叠时，双方规则明确且不同时才能区分。"""
    rule = Field("strategy_rule_id")
    timestamp = Field("dtEventTimeStamp")
    allowed = rule.isnull()
    if risk.strategy_rule_id:
        allowed |= rule == risk.strategy_rule_id
    for first, last, different_rules in sorted(overlaps):
        ambiguous = (timestamp >= first) & (timestamp < last + 1)
        if different_rules:
            ambiguous &= rule.isnull()
        allowed &= ~ambiguous
    return allowed


def single_risk_condition(risk: Risk, start_ms: int, stop_ms: int) -> Criterion:
    """将单查的半开毫秒区间转换为批量判重使用的闭区间。"""
    start = datetime.fromtimestamp(start_ms / 1000, tz=risk.event_time.tzinfo)
    end = datetime.fromtimestamp((stop_ms - 1) / 1000, tz=risk.event_time.tzinfo)
    overlaps = find_overlaps({risk.pk: (risk, start, end)})
    return ownership_condition(risk, overlaps[risk.pk])
