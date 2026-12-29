"""同场景按原 ES 语义共享关联事件，只排除其他场景覆盖的时间段。"""
from collections import defaultdict
from datetime import datetime

from django.db.models import Q
from pypika import Field
from pypika.terms import Criterion

from services.web.risk.constants import RiskStatus
from services.web.risk.exceptions import RiskEventSceneConflict
from services.web.risk.models import Risk
from services.web.risk.utils.event_time import event_millis, window_end

# 重叠首毫秒、末毫秒（均含）。
Overlap = tuple[int, int]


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
        .values_list("risk_id", "strategy_id", "raw_event_id", "scene_id", "event_time", "event_end_time", "status")
    )
    overlaps = defaultdict(set)
    for pk, strategy, raw_id, scene_id, first, last, status in candidates.iterator():
        last = window_end(first, last, status, upper)
        for key, risk, start, end in pairs[strategy, raw_id]:
            if pk == risk.pk or first > end or last < start:
                continue
            # 事件没有场景字段。只有两张单明确属于同一场景时才允许共享。
            if scene_id is not None and scene_id == risk.scene_id:
                continue
            overlaps[key].add((event_millis(max(start, first)), event_millis(min(end, last))))
    return overlaps


def scene_condition(overlaps: set[Overlap]) -> Criterion | None:
    """没有跨场景重叠时，不给原查询追加条件。"""
    if not overlaps:
        return None
    timestamp = Field("dtEventTimeStamp")
    return Criterion.all([(timestamp < first) | (timestamp > last) for first, last in sorted(overlaps)])


def single_risk_condition(risk: Risk, start_ms: int, stop_ms: int) -> Criterion | None:
    """将单查的半开毫秒区间转换为批量场景过滤使用的闭区间。"""
    start = datetime.fromtimestamp(start_ms / 1000, tz=risk.event_time.tzinfo)
    end = datetime.fromtimestamp((stop_ms - 1) / 1000, tz=risk.event_time.tzinfo)
    overlaps = find_overlaps({risk.pk: (risk, start, end)})
    return scene_condition(overlaps[risk.pk])


def verify_event_scenes(risks: list[Risk], rows: list[dict]) -> None:
    """资产快照可能尚未包含新场景的风险，返回本页事件前按命中毫秒批量复核主库。"""
    by_id = {risk.pk: risk for risk in risks}
    windows = {}
    for row in rows:
        risk = by_id.get(row["risk_id"])
        if risk is None:
            continue
        timestamp = row.get("dteventtimestamp")
        if timestamp is None:
            raise RiskEventSceneConflict()
        hit = datetime.fromtimestamp(int(timestamp) / 1000, tz=risk.event_time.tzinfo)
        windows[risk.pk] = (risk, hit, hit)
    if windows and find_overlaps(windows):
        # 过滤单行会使返回的分页和总数不一致。
        raise RiskEventSceneConflict()
