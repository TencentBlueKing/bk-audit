# -*- coding: utf-8 -*-
"""按用户的场景权限批量查询元数据，统计口径与产品场景详情一致。"""

from django.conf import settings
from django.db.models import Prefetch, Q

from apps.meta.models import System
from services.web.scene.constants import SceneStatus
from services.web.scene.exceptions import MCPSceneNotAccessible
from services.web.scene.mcp_tools.permissions import visible_scene_roles
from services.web.scene.mcp_tools.schemas import (
    AuditSceneDetail,
    AuditSceneSummary,
    GetAuditSceneDetailsRequest,
    GetAuditSceneDetailsResponse,
    ListAuditScenesRequest,
    ListAuditScenesResponse,
)
from services.web.scene.models import Scene, SceneDataTable, SceneSystem
from services.web.scene.stats import annotate_scene_counts, get_scene_stats
from services.web.strategy_v2.models import Strategy


def _summary(scene, roles, stats):
    return AuditSceneSummary(
        scene_id=scene.pk,
        name=scene.name,
        description=scene.description,
        status=scene.status,
        status_label=scene.get_status_display(),
        my_roles=roles[scene.pk],
        is_all_systems=scene.is_all_systems,
        system_count=scene.system_count,
        table_count=scene.table_count,
        strategy_count=stats[scene.pk]["strategy_count"],
        active_risk_count=stats[scene.pk]["risk_count"],
    )


def list_scenes(username: str, request: ListAuditScenesRequest) -> ListAuditScenesResponse:
    roles = visible_scene_roles(username)
    queryset = Scene.objects.filter(scene_id__in=roles, status=SceneStatus.ENABLED).only(
        "scene_id", "name", "description", "status"
    )
    if request.keyword:
        queryset = queryset.filter(Q(name__icontains=request.keyword) | Q(description__icontains=request.keyword))
    total = queryset.count()
    offset = (request.page - 1) * request.page_size
    rows = []
    if offset < total:
        rows = list(annotate_scene_counts(queryset).order_by("-scene_id")[offset : offset + request.page_size])
    stats = get_scene_stats([scene.pk for scene in rows])
    return ListAuditScenesResponse(
        scenes=[_summary(scene, roles, stats) for scene in rows],
        total=total,
        page=request.page,
        page_size=request.page_size,
        has_more=offset + len(rows) < total,
    )


def _system_details(scenes):
    ids = {row.system_id for scene in scenes for row in scene.scene_systems.all()}
    systems = System.objects.filter(namespace=settings.DEFAULT_NAMESPACE, system_id__in=ids)
    metadata = {row.system_id: row for row in systems.only("system_id", "name", "audit_status")}
    result = {}
    for scene in scenes:
        result[scene.pk] = []
        for row in scene.scene_systems.all():
            system = metadata.get(row.system_id)
            result[scene.pk].append(
                {
                    "system_id": row.system_id,
                    "system_name": system.name if system and system.name else row.system_id,
                    "audit_status": system.audit_status if system else None,
                }
            )
    return result


def get_scene_details(username: str, request: GetAuditSceneDetailsRequest) -> GetAuditSceneDetailsResponse:
    roles = visible_scene_roles(username)
    ids = request.scene_ids
    queryset = Scene.objects.filter(scene_id__in=roles.keys() & set(ids), status=SceneStatus.ENABLED)
    if request.include_systems:
        queryset = queryset.prefetch_related(
            Prefetch(
                "scene_systems",
                queryset=SceneSystem.objects.exclude(system_id="").only("scene_id", "system_id").order_by("system_id"),
            )
        )
    if request.include_tables:
        queryset = queryset.prefetch_related(
            Prefetch("scene_tables", queryset=SceneDataTable.objects.only("scene_id", "table_id").order_by("table_id"))
        )
    scenes = {scene.pk: scene for scene in annotate_scene_counts(queryset)}
    if len(ids) == 1 and not scenes:
        raise MCPSceneNotAccessible()

    stats = get_scene_stats(list(scenes))
    systems = _system_details(scenes.values()) if request.include_systems else {}
    names = {}
    if request.include_strategies:
        strategy_ids = {pk for row in stats.values() for pk in row["strategy_ids"]}
        names = dict(Strategy.objects.filter(strategy_id__in=strategy_ids).values_list("strategy_id", "strategy_name"))

    items = []
    for pk in ids:
        if pk not in scenes:
            continue
        scene = scenes[pk]
        strategies = None
        if request.include_strategies:
            strategies = [
                {"strategy_id": sid, "strategy_name": names[sid]} for sid in stats[pk]["strategy_ids"] if sid in names
            ]
        items.append(
            AuditSceneDetail(
                **_summary(scene, roles, stats).model_dump(),
                managers=scene.managers,
                user_count=len(scene.users),
                users=scene.users if request.include_members else None,
                systems=systems.get(pk),
                systems_hint="请通过 mcp_list_audit_systems 获取可检索的已接入系统。" if scene.is_all_systems else None,
                tables=[{"table_id": row.table_id} for row in scene.scene_tables.all()]
                if request.include_tables
                else None,
                strategies=strategies,
            )
        )
    return GetAuditSceneDetailsResponse(
        items=items,
        missing_or_unauthorized_scene_ids=[pk for pk in ids if pk not in scenes],
        requested_count=len(ids),
        returned_count=len(items),
    )
