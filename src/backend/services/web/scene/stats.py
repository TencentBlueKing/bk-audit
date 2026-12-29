# -*- coding: utf-8 -*-
"""场景列表、详情及 MCP 共用的批量关联统计。"""

from collections import defaultdict

from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.db.models import (
    Case,
    Count,
    Exists,
    IntegerField,
    OuterRef,
    Subquery,
    Value,
    When,
)
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.meta.constants import SystemAuditStatusEnum
from apps.meta.models import System
from services.web.risk.models import Risk
from services.web.scene.constants import (
    SCENE_RISK_COUNT_ACTIVE_DISPLAY_STATUSES,
    SCENE_RISK_COUNT_DEFAULT_MONTHS,
    ResourceVisibilityType,
)
from services.web.scene.models import ResourceBindingScene, SceneSystem
from services.web.strategy_v2.constants import StrategySource
from services.web.strategy_v2.models import Strategy


def annotate_scene_counts(queryset):
    """全系统场景按已接入系统统计，普通场景按绑定记录统计。"""
    is_all_systems_queryset = SceneSystem.objects.filter(scene_id=OuterRef("scene_id"), is_all_systems=True)
    accessed_system_count_queryset = (
        System.objects.filter(audit_status=SystemAuditStatusEnum.ACCESSED)
        .exclude(system_id="")
        .order_by()
        .values("audit_status")
        .annotate(count=Count("system_id", distinct=True))
        .values("count")[:1]
    )
    return queryset.annotate(
        table_count=Count("scene_tables", distinct=True),
        is_all_systems=Exists(is_all_systems_queryset),
    ).annotate(
        system_count=Case(
            When(
                is_all_systems=True,
                then=Coalesce(Subquery(accessed_system_count_queryset, output_field=IntegerField()), Value(0)),
            ),
            default=Count("scene_systems", distinct=True),
            output_field=IntegerField(),
        ),
    )


def get_scene_stats(
    scene_ids,
    *,
    risk_count_start_time=None,
    risk_count_end_time=None,
    risk_count_default_months=SCENE_RISK_COUNT_DEFAULT_MONTHS,
    risk_count_display_statuses=SCENE_RISK_COUNT_ACTIVE_DISPLAY_STATUSES,
    strategy_count_statuses=None,
):
    """默认与场景详情一致。策略展示状态的限定不影响统计风险时的策略范围。"""
    if not scene_ids:
        return {}
    raw_scene_strategy_ids_map = defaultdict(set)
    raw_strategy_ids = set()
    bindings = ResourceBindingScene.objects.filter(
        scene_id__in=scene_ids,
        scene__is_deleted=False,
        binding__resource_type=ResourceVisibilityType.STRATEGY,
    ).values_list("scene_id", "binding__resource_id")
    for scene_id, strategy_id_str in bindings:
        try:
            strategy_id = int(strategy_id_str)
        except (TypeError, ValueError):
            continue
        raw_scene_strategy_ids_map[scene_id].add(strategy_id)
        raw_strategy_ids.add(strategy_id)

    valid_strategy_ids = set()
    if raw_strategy_ids:
        valid_strategy_ids = set(
            Strategy.objects.filter(
                strategy_id__in=raw_strategy_ids,
                is_deleted=False,
                namespace=settings.DEFAULT_NAMESPACE,
            )
            .exclude(source=StrategySource.SYSTEM)
            .values_list("strategy_id", flat=True)
        )

    strategy_count_ids = valid_strategy_ids
    if valid_strategy_ids and strategy_count_statuses:
        strategy_count_ids = set(
            Strategy.objects.filter(
                strategy_id__in=valid_strategy_ids,
                status__in=strategy_count_statuses,
            ).values_list("strategy_id", flat=True)
        )

    strategy_risk_count_map = {}
    if valid_strategy_ids:
        risk_queryset = Risk.objects.filter(strategy_id__in=valid_strategy_ids)
        if risk_count_display_statuses:
            risk_queryset = risk_queryset.filter(display_status__in=risk_count_display_statuses)
        if not (risk_count_start_time or risk_count_end_time) and risk_count_default_months:
            risk_count_end_time = timezone.now()
            risk_count_start_time = risk_count_end_time - relativedelta(months=risk_count_default_months)
        if risk_count_start_time:
            risk_queryset = risk_queryset.filter(event_time__gte=risk_count_start_time)
        if risk_count_end_time:
            risk_queryset = risk_queryset.filter(event_time__lt=risk_count_end_time)
        strategy_risk_count_map = {
            item["strategy_id"]: item["count"]
            for item in risk_queryset.values("strategy_id").annotate(count=Count("risk_id"))
        }

    result = {}
    for scene_id in scene_ids:
        bound_ids = raw_scene_strategy_ids_map[scene_id] & valid_strategy_ids
        display_ids = sorted(bound_ids & strategy_count_ids)
        result[scene_id] = {
            "strategy_ids": display_ids,
            "strategy_count": len(display_ids),
            "risk_count": sum(strategy_risk_count_map.get(strategy_id, 0) for strategy_id in bound_ids),
        }
    return result
