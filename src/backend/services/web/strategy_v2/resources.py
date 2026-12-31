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

import abc
import datetime
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import cached_property
from typing import Any, Dict, List, Optional

from bk_resource import CacheResource, api, resource
from bk_resource.base import Empty
from bk_resource.exceptions import APIRequestError
from bk_resource.utils.cache import CacheTypeItem
from bk_resource.utils.common_utils import get_md5
from blueapps.utils.logger import logger
from blueapps.utils.request_provider import get_local_request, get_request_username
from django.conf import settings
from django.db import models, transaction
from django.db.models import Count, IntegerField, Max, OuterRef, Q, QuerySet, Subquery
from django.db.models.aggregates import Min
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy
from pypika import Field
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.settings import api_settings

from apps.audit.resources import AuditMixinResource
from apps.feature.constants import FeatureTypeChoices
from apps.feature.handlers import FeatureHandler
from apps.meta.constants import (
    GLOBAL_CONFIG_LEVEL_INSTANCE,
    NO_TAG_ID,
    NO_TAG_NAME,
    ConfigLevelChoices,
)
from apps.meta.handlers.tag_binding import create_missing_tag_bindings_in_order
from apps.meta.models import (
    DataMap,
    EnumMappingRelatedType,
    GlobalMetaConfig,
    System,
    Tag,
)
from apps.meta.serializers import EnumMappingSerializer
from apps.meta.utils.fields import (
    ACTION_ID,
    DIMENSION_FIELD_TYPES,
    EXTEND_DATA,
    FILED_DISPLAY_NAME_ALIAS_KEY,
    PYTHON_TO_ES,
    SNAPSHOT_USER_INFO,
    SNAPSHOT_USER_INFO_HIDE_FIELDS,
    STRATEGY_DISPLAY_FIELDS,
    SYSTEM_ID,
)
from apps.meta.utils.format import preprocess_data
from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.drf import ActionPermission
from apps.permission.handlers.resource_types import ResourceEnum
from apps.permission.handlers.service import PermissionService
from core.exceptions import PermissionException
from core.observability import submit_with_observation_context
from core.utils.data import choices_to_dict, compare_dict_specific_keys
from core.utils.page import paginate_queryset
from core.utils.retry import FuncRunner
from services.web.analyze.constants import (
    BaseControlTypeChoices,
    FilterOperator,
    OffsetUnit,
)
from services.web.analyze.controls.base import BaseControl
from services.web.analyze.tasks import call_controller
from services.web.analyze.utils import is_asset
from services.web.bkbase import flow as bkbase_flow
from services.web.bkbase import metadata as bkbase_metadata
from services.web.bkbase import permissions as bkbase_permissions
from services.web.bkbase import query as bkbase_query
from services.web.bkbase.common import get_bkbase_context, get_bkbase_version
from services.web.bkbase.constants import BKBaseVersion
from services.web.bkbase.exceptions import (
    BKBaseFlowOperationPending,
    BKBaseResourceMappingError,
)
from services.web.common.caller_permission import (
    CurrentType,
    assert_caller_context_permission,
)
from services.web.entry.constants import INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY
from services.web.query.utils.search_config import QueryConditionOperator
from services.web.risk.constants import (
    RAW_EVENT_ID_REMARK,
    EventMappingFields,
    RiskMetaFields,
    RiskStatus,
)
from services.web.risk.models import Risk
from services.web.risk.permissions import RiskViewPermission
from services.web.risk.report.task_submitter import submit_render_task
from services.web.risk.report_config import ReportConfig
from services.web.scene.binding_validation import assert_binding_relation_integrity
from services.web.scene.constants import (
    BindingType,
    ResourceVisibilityType,
    VisibilityScope,
)
from services.web.scene.filters import (
    BindingMetadataHelper,
    CompositeScopeFilter,
    SceneScopeFilter,
)
from services.web.scene.models import (
    ResourceBinding,
    ResourceBindingScene,
    ResourceBindingSystem,
    Scene,
)
from services.web.strategy_v2.constants import (
    CONFIGS_SELECT_COMPARE_FIELDS,
    EVENT_BASIC_CONFIG_FIELD,
    EVENT_BASIC_CONFIG_REMOTE_FIELDS,
    EVENT_BASIC_CONFIG_SORT_FIELD,
    HAS_UPDATE_TAG_ID,
    HAS_UPDATE_TAG_NAME,
    REMOTE_UPDATE_FIELDS,
    STRATEGY_RISK_DEFAULT_INTERVAL,
    EventInfoField,
    LinkTableJoinType,
    LinkTableTableType,
    ListTableType,
    MappingType,
    RiskLevel,
    RuleAuditAggregateType,
    RuleAuditConditionOperator,
    RuleAuditConfigType,
    RuleAuditFieldType,
    RuleAuditSourceType,
    RuleAuditWhereConnector,
    StrategyAlgorithmOperator,
    StrategyFieldSourceEnum,
    StrategyOperator,
    StrategyReportStatus,
    StrategySource,
    StrategyStatusChoices,
    StrategyType,
    TableType,
)
from services.web.strategy_v2.exceptions import (
    ControlChangeError,
    LinkTableHasStrategy,
    NotSupportSourceType,
    StrategyPendingError,
    StrategyTypeCanNotChange,
)
from services.web.strategy_v2.handlers.rule_audit import RuleAuditSQLBuilder
from services.web.strategy_v2.handlers.strategy_running_status import (
    StrategyRunningStatusHandler,
)
from services.web.strategy_v2.models import (
    LinkTable,
    LinkTableAuditInstance,
    LinkTableTag,
    Strategy,
    StrategyAuditInstance,
    StrategyTag,
    StrategyTool,
)
from services.web.strategy_v2.permissions import (
    get_strategy_binding_type,
    require_platform_strategy_permission,
)
from services.web.strategy_v2.rt_preview import RTPreviewPermission
from services.web.strategy_v2.serializers import (
    INIT_STRATEGY_REQUEST,
    AggregationFunctionResponseSerializer,
    BulkGetRTFieldsRequestSerializer,
    BulkGetRTFieldsResponseSerializer,
    CreateLinkTableRequestSerializer,
    CreateLinkTableResponseSerializer,
    CreateStrategyRequestSerializer,
    CreateStrategyResponseSerializer,
    EnumMappingByCollectionKeysWithCallerSerializer,
    EnumMappingByCollectionWithCallerSerializer,
    GetEventInfoFieldsRequestSerializer,
    GetEventInfoFieldsResponseSerializer,
    GetLinkTableRequestSerializer,
    GetLinkTableResponseSerializer,
    GetRTFieldsRequestSerializer,
    GetRTFieldsResponseSerializer,
    GetRTLastDataRequestSerializer,
    GetRTMetaRequestSerializer,
    GetStrategyCommonResponseSerializer,
    GetStrategyDisplayInfoRequestSerializer,
    GetStrategyFieldValueRequestSerializer,
    GetStrategyFieldValueResponseSerializer,
    GetStrategyStatusRequestSerializer,
    LinkTableInfoSerializer,
    ListLinkTableAllRequestSerializer,
    ListLinkTableAllResponseSerializer,
    ListLinkTableRequestSerializer,
    ListLinkTableResponseSerializer,
    ListLinkTableTagsRequestSerializer,
    ListLinkTableTagsResponseSerializer,
    ListProjectTablesRequestSerializer,
    ListStrategyAllRequestSerializer,
    ListStrategyFieldsRequestSerializer,
    ListStrategyFieldsResponseSerializer,
    ListStrategyRequestSerializer,
    ListStrategyResponseSerializer,
    ListStrategyTagsRequestSerializer,
    ListStrategyTagsResponseSerializer,
    ListTableProjectsRequestSerializer,
    ListTablesRequestSerializer,
    PreviewReportRequestSerializer,
    PreviewReportResponseSerializer,
    RetrieveStrategyRequestSerializer,
    RetryStrategyRequestSerializer,
    RiskVariableResponseSerializer,
    RuleAuditSourceTypeCheckReqSerializer,
    RuleAuditSourceTypeCheckRespSerializer,
    StrategyDetailSerializer,
    StrategyInfoSerializer,
    StrategyRunningStatusListReqSerializer,
    StrategyRunningStatusListRespSerializer,
    ToggleStrategyRequestSerializer,
    UpdateLinkTableRequestSerializer,
    UpdateLinkTableResponseSerializer,
    UpdateStrategyRequestSerializer,
    UpdateStrategyResponseSerializer,
)
from services.web.strategy_v2.utils.field_value import FieldValueHandler
from services.web.strategy_v2.utils.table import (
    RuleAuditSourceTypeChecker,
    TableHandler,
    enhance_rt_fields,
    list_scoped_v4_tables,
)


class StrategyV2Base(AuditMixinResource, abc.ABC):
    tags = ["StrategyV2"]
    audit_resource_type = ResourceEnum.STRATEGY

    def _save_tags(self, strategy_id: int, tag_names: list) -> None:
        tags = resource.meta.save_tags([{"tag_name": t} for t in tag_names]) if tag_names else []
        desired_tag_ids = {t["tag_id"] for t in tags}
        relation_qs = StrategyTag.objects.filter(strategy_id=strategy_id)
        existing_tag_ids = set(relation_qs.values_list("tag_id", flat=True))
        relation_qs.exclude(tag_id__in=desired_tag_ids).delete()
        create_missing_tag_bindings_in_order(
            relation_model=StrategyTag,
            relation_resource_field="strategy_id",
            resource_uid=strategy_id,
            tag_names=tag_names,
            tags=tags,
            existing_tag_ids=existing_tag_ids,
        )

    def _save_strategy_tools(self, strategy: Strategy, validated_request_data: dict) -> None:
        StrategyTool.objects.filter(strategy=strategy).delete()

        tools_to_create = []
        field_config_map = [
            (StrategyFieldSourceEnum.BASIC.value, "event_basic_field_configs"),
            (StrategyFieldSourceEnum.DATA.value, "event_data_field_configs"),
            (StrategyFieldSourceEnum.EVIDENCE.value, "event_evidence_field_configs"),
            (StrategyFieldSourceEnum.RISK_META.value, "risk_meta_field_config"),
        ]

        for field_source, config_key in field_config_map:
            for field_cfg in validated_request_data.get(config_key, []):
                drill_config = field_cfg.get("drill_config", [])

                for drill in drill_config:
                    tool = drill.get("tool", {})

                    if not tool.get("uid"):
                        continue

                    tools_to_create.append(
                        StrategyTool(
                            strategy=strategy,
                            field_name=field_cfg.get("field_name"),
                            tool_uid=tool["uid"],
                            tool_version=tool.get("version"),
                            field_source=field_source,
                        )
                    )

        if tools_to_create:
            # 批量创建 StrategyTool 对象
            StrategyTool.objects.bulk_create(tools_to_create)

    @staticmethod
    def has_sql_override(validated_request_data: dict) -> bool:
        """
        判断请求中是否显式携带可用的 SQL
        """

        sql_value = validated_request_data.get("sql", Empty)
        return sql_value not in [Empty, None, ""]

    @staticmethod
    def get_base_control_type(strategy_type: str) -> Optional[str]:
        """
        获取基础控制类型
        """

        return {
            StrategyType.RULE: BaseControlTypeChoices.RULE_AUDIT.value,
            StrategyType.MODEL: BaseControlTypeChoices.CONTROL.value,
        }.get(strategy_type)

    def build_rule_audit_sql(self, strategy: Strategy) -> str:
        """
        构建规则审计SQL
        """

        return RuleAuditSQLBuilder(strategy).build_sql()

    @staticmethod
    def calc_rules_digest(strategy: Strategy) -> Optional[str]:
        """
        计算发现规则摘要：对进入 SQL 构造的规则属性(rule_id, 匹配顺序, where, having)做 hash,当hash变化时flow需重建
        """
        rules = list(strategy.rules.filter(is_deleted=False))
        if not rules:
            return None
        rule_order = strategy.rule_order or []
        order_index = {rid: idx for idx, rid in enumerate(rule_order)}
        ordered = sorted(rules, key=lambda r: order_index.get(r.rule_id, len(rule_order)))
        digest_items = []
        for rule in ordered:
            conditions = rule.conditions or {}
            digest_items.append(
                {
                    "rule_id": rule.rule_id,
                    "where": conditions.get("where"),
                    "having": conditions.get("having"),
                }
            )
        return get_md5(json.dumps(digest_items, sort_keys=True, ensure_ascii=False))

    @staticmethod
    def _soft_delete_rules(rules: List[Any]) -> None:
        """
        软删发现规则/分派规则并重命名：释放 (strategy, rule_name) 唯一约束，避免软删后同名重建触发 unique_together
        """
        for rule in rules:
            max_length = rule._meta.get_field("rule_name").max_length
            suffix = f"__deleted_{rule.rule_id}"
            rule.rule_name = f"{rule.rule_name[: max_length - len(suffix)]}{suffix}"
            rule.is_deleted = True
            rule.save(update_fields=["rule_name", "is_deleted"])

    @staticmethod
    def _dedupe_rule_names(rules_data: List[dict]) -> None:
        """
        草稿免业务校验：规则名兜底补默认值并去重，规避 (strategy, rule_name) 唯一约束
        """
        seen = set()
        for idx, rule in enumerate(rules_data, start=1):
            name = str(rule.get("rule_name") or "").strip() or f"rule_{idx}"
            name = name[:64]
            unique, suffix = name, 1
            while unique in seen:
                suffix += 1
                tail = f"_{suffix}"
                unique = f"{name[: 64 - len(tail)]}{tail}"
            seen.add(unique)
            rule["rule_name"] = unique

    @staticmethod
    def _sync_strategy_rules(strategy: Strategy, rules_data: Optional[List[dict]]) -> None:
        """
        同步发现规则子表（软删缺失规则、更新/新建传入规则）

        - 请求中有 rule_id → 保留并更新
        - 请求中无 rule_id → 新建
        - 数据库有但请求中没有 → 软删（重命名释放唯一约束）
        - rule_order 严格按请求顺序重建
        """
        from services.web.strategy_v2.models import StrategyRule

        if rules_data is None:
            return
        # 本策略已有的（未软删）规则 id 集合
        existing_ids = set(strategy.rules.filter(is_deleted=False).values_list("rule_id", flat=True))
        keep_ids = [r.get("rule_id") for r in rules_data if r.get("rule_id")]
        # 软删未出现在请求中的规则（仅限本策略范围内）
        StrategyV2Base._soft_delete_rules(list(strategy.rules.exclude(rule_id__in=keep_ids).filter(is_deleted=False)))
        ordered_ids: List[int] = []
        for rule_data in rules_data:
            rule_id = rule_data.get("rule_id")
            # 越权校验：传入的 rule_id 必须属于本策略，避免误操作系统其他策略的规则
            if rule_id and rule_id not in existing_ids:
                raise serializers.ValidationError(gettext("发现规则[rule_id=%s]不属于当前策略，无法更新") % rule_id)
            fields = {
                "rule_name": rule_data["rule_name"],
                "conditions": rule_data.get("conditions") or {"where": None, "having": None},
                "risk_title": rule_data.get("risk_title"),
                "risk_level": rule_data.get("risk_level"),
                "risk_hazard": rule_data.get("risk_hazard"),
                "risk_guidance": rule_data.get("risk_guidance"),
                "processor": rule_data.get("processor") or [],
                "follower": rule_data.get("follower") or [],
                "deadline_config": rule_data.get("deadline_config") or {},
                "notice_template_config": rule_data.get("notice_template_config") or {},
            }
            if rule_id:
                rule = strategy.rules.filter(rule_id=rule_id, is_deleted=False).first()
                if rule is None:
                    raise serializers.ValidationError(gettext("发现规则[rule_id=%s]不属于当前策略，无法更新") % rule_id)
                for key, val in fields.items():
                    setattr(rule, key, val)
                rule.save(update_fields=list(fields.keys()))
            else:
                rule = StrategyRule.objects.create(strategy=strategy, **fields)
                rule_id = rule.rule_id
            if rule_id not in ordered_ids:
                ordered_ids.append(rule_id)
        strategy.rule_order = ordered_ids
        strategy.save(update_fields=["rule_order"])

    @staticmethod
    def _sync_dispatch_rules(strategy: Strategy, dispatch_rules_data: Optional[List[dict]]) -> None:
        """
        同步分派规则子表（软删缺失规则、更新/新建传入规则）

        - 请求中有 rule_id → 保留并更新
        - 请求中无 rule_id → 新建
        - 数据库有但请求中没有 → 软删（重命名释放唯一约束）
        - dispatch_rule_order 严格按请求顺序重建
        """
        from services.web.strategy_v2.models import DispatchRule

        if dispatch_rules_data is None:
            return
        # 本策略已有的（未软删）规则 id 集合
        existing_ids = set(strategy.dispatch_rules.filter(is_deleted=False).values_list("rule_id", flat=True))
        keep_ids = [r.get("rule_id") for r in dispatch_rules_data if r.get("rule_id")]
        StrategyV2Base._soft_delete_rules(
            list(strategy.dispatch_rules.exclude(rule_id__in=keep_ids).filter(is_deleted=False))
        )
        ordered_ids: List[int] = []
        for rule_data in dispatch_rules_data:
            rule_id = rule_data.get("rule_id")
            # 越权校验：传入的 rule_id 必须属于本策略，避免误操作系统其他策略的规则
            if rule_id and rule_id not in existing_ids:
                raise serializers.ValidationError(gettext("分派规则[rule_id=%s]不属于当前策略，无法更新") % rule_id)
            fields = {
                "rule_name": rule_data["rule_name"],
                "conditions": rule_data.get("conditions") or {},
                "target_scene_id": rule_data["target_scene_id"],
                "processor": rule_data.get("processor") or [],
                "follower": rule_data.get("follower") or [],
                "confirmer": rule_data.get("confirmer") or [],
                "dispatch_mode": rule_data.get("dispatch_mode"),
                "is_default": bool(rule_data.get("is_default")),
                "deadline_config": rule_data.get("deadline_config") or {},
                "notice_template_config": rule_data.get("notice_template_config") or {},
            }
            if rule_id:
                rule = strategy.dispatch_rules.filter(rule_id=rule_id, is_deleted=False).first()
                if rule is None:
                    raise serializers.ValidationError(gettext("分派规则[rule_id=%s]不属于当前策略，无法更新") % rule_id)
                for key, val in fields.items():
                    setattr(rule, key, val)
                rule.save(update_fields=list(fields.keys()))
            else:
                rule = DispatchRule.objects.create(strategy=strategy, **fields)
                rule_id = rule.rule_id
            if rule_id not in ordered_ids:
                ordered_ids.append(rule_id)
        strategy.dispatch_rule_order = ordered_ids
        strategy.save(update_fields=["dispatch_rule_order"])

    def _check_source_type(self, validated_request_data):
        """
        校验 source_type 是否支持
        """

        # 只对规则审计校验
        strategy_type = validated_request_data.get("strategy_type")
        if strategy_type != StrategyType.RULE.value:
            return

        configs = validated_request_data.get("configs", {})
        if not configs:
            return
        data_source: dict = configs["data_source"]
        source_type = data_source.get("source_type")
        try:
            support_source_types = resource.strategy_v2.rule_audit_source_type_check(
                {
                    "namespace": validated_request_data["namespace"],
                    "config_type": configs["config_type"],
                    "rt_id": data_source.get("rt_id"),
                    "link_table": data_source.get("link_table"),
                }
            )["support_source_types"]
        except APIRequestError as e:
            logger.error(f"[{self.__class__.__name__}] get support_source_types error{e}.")
            return
        if source_type not in support_source_types:
            raise NotSupportSourceType(source_type=source_type, support_source_types=support_source_types)

    def update_enum_mappings(
        self,
        enum_mapping: dict,
        strategy_id: int,
        field_name: str,
        field_category: str,
    ):
        """
        Generate immutable collection_id based on strategy_id, field_category, and field_name,
        then batch update enum mappings.
        """
        # override collection_id to ensure uniqueness and immutability
        field_type = field_category.replace('event_', '').replace('_field_configs', '')
        enum_mapping['collection_id'] = f"{strategy_id}_{field_type}_{field_name}"
        enum_mapping['related_object_id'] = str(strategy_id)
        enum_mapping['related_type'] = EnumMappingRelatedType.STRATEGY.value
        resource.meta.batch_update_enum_mappings(**enum_mapping)

    def delete_enum_mappings(self, strategy_id: int):
        collection_ids = resource.meta.get_enum_mappings_relation(
            related_object_id=str(strategy_id), related_type=EnumMappingRelatedType.STRATEGY.value
        )
        for collection_id in collection_ids:
            resource.meta.batch_update_enum_mappings(
                collection_id=collection_id,
                related_type=EnumMappingRelatedType.STRATEGY.value,
                related_object_id=str(strategy_id),
                mappings=[],
            )

    @staticmethod
    def attach_binding_visibility(strategies: List[Strategy]) -> None:
        """
        将策略的ResourceBinding信息读取并存入属性visibility中，并将该属性绑定到strategy实例上
        供列表/详情响应序列化器输出，用于在列表中展示分派场景/全局tag
        """
        strategy_ids = [str(s.strategy_id) for s in strategies]
        if not strategy_ids:
            return
        bindings = ResourceBinding.objects.filter(
            resource_type=ResourceVisibilityType.STRATEGY,
            resource_id__in=strategy_ids,
        )
        scene_rows = ResourceBindingScene.objects.filter(binding__in=bindings, scene__is_deleted=False).values_list(
            "binding_id", "scene_id"
        )
        system_rows = ResourceBindingSystem.objects.filter(binding__in=bindings).values_list("binding_id", "system_id")
        binding_scene_map: Dict[str, List[int]] = {}
        for binding_id, scene_id in scene_rows:
            binding_scene_map.setdefault(str(binding_id), []).append(scene_id)
        binding_system_map: Dict[str, List[str]] = {}
        for binding_id, system_id in system_rows:
            binding_system_map.setdefault(str(binding_id), []).append(system_id)
        binding_map = {str(b.resource_id): b for b in bindings}
        for strategy in strategies:
            binding = binding_map.get(str(strategy.strategy_id))
            if binding is None:
                setattr(strategy, "visibility", None)
                continue
            setattr(
                strategy,
                "visibility",
                {
                    "binding_type": binding.binding_type,
                    "visibility_type": binding.visibility_type,
                    "scene_ids": binding_scene_map.get(str(binding.id), []),
                    "system_ids": binding_system_map.get(str(binding.id), []),
                },
            )

    @staticmethod
    def attach_scene_risk_counts(strategies: List[Strategy], risk_start_time, scene_id=None) -> None:
        """
        为全局策略附加按场景分组的风险数。

        从 Risk 表按 strategy_id + scene_id 分组统计，挂载到策略实例的 scene_risk_counts 属性。
        场景策略不附加（其 scene_risk_counts 保持空列表）。

        :param scene_id: 传入时仅统计该场景的风险数（场景视角），为 None 时统计全量（平台管理视角）
        """
        if not strategies:
            return
        # 筛选出全局策略 ID
        strategy_ids = [s.strategy_id for s in strategies]
        platform_resource_ids = set(
            ResourceBinding.objects.filter(
                resource_type=ResourceVisibilityType.STRATEGY,
                resource_id__in=[str(sid) for sid in strategy_ids],
                binding_type=BindingType.PLATFORM_BINDING,
            ).values_list("resource_id", flat=True)
        )
        platform_strategy_ids = [sid for sid in strategy_ids if str(sid) in platform_resource_ids]
        if not platform_strategy_ids:
            for s in strategies:
                if not hasattr(s, 'scene_risk_counts'):
                    s.scene_risk_counts = []
            return
        # 一次性查询全局策略的按场景风险数
        qs_filter = {
            "strategy_id__in": platform_strategy_ids,
            "event_time__gte": risk_start_time,
            "scene_id__isnull": False,
        }
        if scene_id is not None:
            qs_filter["scene_id"] = scene_id
            # 场景视角：排除待确认单据
            qs_filter["status__in"] = [s for s in RiskStatus.values if s != RiskStatus.PENDING_CONFIRM]
        scene_risk_qs = Risk.objects.filter(**qs_filter).values('strategy_id', 'scene_id').annotate(count=Count('*'))
        scene_risk_map: Dict[int, List[Dict]] = defaultdict(list)
        for row in scene_risk_qs:
            scene_risk_map[row['strategy_id']].append({"scene_id": row['scene_id'], "risk_count": row['count']})
        for s in strategies:
            if scene_id is not None and s.strategy_id in platform_strategy_ids:
                # 场景视角：即使风险数为0，也返回该场景的记录
                s.scene_risk_counts = scene_risk_map.get(s.strategy_id, [{"scene_id": scene_id, "risk_count": 0}])
            else:
                s.scene_risk_counts = scene_risk_map.get(s.strategy_id, [])

    @staticmethod
    def sync_platform_binding_scenes(strategy: Strategy) -> None:
        """
        创建/更新策略时同步全局策略的可见场景

        语义：全局策略对平台管理员（MANAGE_PLATFORM）和分派规则的目标场景可见，
        可见场景集合 = 未软删分派规则的 target_scene_id 并集（含默认规则）；
        visibility_type=SPECIFIC_SCENES
        """
        binding = ResourceBinding.objects.filter(
            resource_type=ResourceVisibilityType.STRATEGY,
            resource_id=str(strategy.strategy_id),
            binding_type=BindingType.PLATFORM_BINDING,
        ).first()
        if binding is None:
            # 无平台绑定：先判断是否场景策略（已有 scene binding），是则无需平台绑定直接返回；
            has_scene_binding = ResourceBindingScene.objects.filter(
                binding__resource_type=ResourceVisibilityType.STRATEGY,
                binding__resource_id=str(strategy.strategy_id),
            ).exists()
            if has_scene_binding:
                # 场景策略无平台绑定，无需同步
                return
            # 全局策略草稿首次提交（草稿期未创建平台绑定），在此补建 PLATFORM_BINDING
            binding = ResourceBinding.objects.create(
                resource_type=ResourceVisibilityType.STRATEGY,
                resource_id=str(strategy.strategy_id),
                binding_type=BindingType.PLATFORM_BINDING,
                visibility_type=VisibilityScope.SPECIFIC_SCENES,
            )
        target_scene_ids = set(
            strategy.dispatch_rules.filter(is_deleted=False).values_list("target_scene_id", flat=True)
        )
        if not target_scene_ids:
            # 保证全局策略必有分派规则；空集仅可能来自并发编辑/存量脏数据，
            logger.warning(
                "[SyncPlatformVisibility] strategy %s has no active dispatch rule, keep binding scenes unchanged",
                strategy.strategy_id,
            )
            return
        binding.visibility_type = VisibilityScope.SPECIFIC_SCENES
        binding.save(update_fields=["visibility_type"])
        # 移除多余场景关联、补建缺失
        current_scene_ids = set(binding.binding_scenes.values_list("scene_id", flat=True))
        binding.binding_scenes.filter(scene_id__in=(current_scene_ids - target_scene_ids)).delete()
        binding.binding_systems.all().delete()
        ResourceBindingScene.objects.bulk_create(
            [
                ResourceBindingScene(binding=binding, scene_id=scene_id)
                for scene_id in target_scene_ids - current_scene_ids
            ],
            ignore_conflicts=True,
        )
        assert_binding_relation_integrity(binding)

    @staticmethod
    def ensure_active_scene_binding_or_404(strategy_id: int, allow_draft: bool = False) -> None:
        # 确保策略有有效的绑定关系
        # allow_draft=True 时，草稿策略允许“无绑定”（草稿期全局策略尚未创建平台绑定，
        # 由提交时 sync_platform_binding_scenes 补建），不视其为非法状态
        if allow_draft:
            return
        has_scene_binding = ResourceBindingScene.objects.filter(
            scene__is_deleted=False,
            binding__resource_type=ResourceVisibilityType.STRATEGY,
            binding__resource_id=str(strategy_id),
        ).exists()
        has_platform_binding = ResourceBinding.objects.filter(
            resource_type=ResourceVisibilityType.STRATEGY,
            resource_id=str(strategy_id),
            binding_type=BindingType.PLATFORM_BINDING,
        ).exists()
        if not (has_scene_binding or has_platform_binding):
            raise Http404


class CreateStrategy(StrategyV2Base):
    """
    创建策略时附带枚举映射示例。
    ```
    {
            "strategy_name": "demo",
            "strategy_type": "model",
            "event_basic_field_configs": [
                {
                    "field_name": "status",
                    "display_name": "Status",
                    "is_priority": false,
                    "duplicate_field": false,
                    "enum_mappings": {
                        "collection_id": "status_collection_112233", # 枚举名字全局唯一，建议生成随机值
                        "mappings": [
                            {"key": "1", "name": "Running"},
                            {"key": "0", "name": "Stopped"}
                        ]
                    }
                }
            ]
        }
    ```
    """

    name = gettext_lazy("Create Strategy")
    RequestSerializer = CreateStrategyRequestSerializer
    ResponseSerializer = CreateStrategyResponseSerializer
    audit_action = ActionEnum.CREATE_STRATEGY

    def request_for_init(self, params: dict) -> dict:
        """内部初始化仍走完整 request 校验，归属能力不来自任何公开请求参数。"""
        token = INIT_STRATEGY_REQUEST.set(self)
        try:
            return self.request(params)
        finally:
            INIT_STRATEGY_REQUEST.reset(token)

    @staticmethod
    def _lock_init_claim(params):
        """在本地创建事务内锁定唯一归属；已有 ID 只返回原策略，不重新调度。"""
        claim, _ = GlobalMetaConfig.objects.select_for_update().get_or_create(
            config_level=ConfigLevelChoices.GLOBAL.value,
            instance_key=GLOBAL_CONFIG_LEVEL_INSTANCE,
            config_key=INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY,
            defaults={"config_value": None},
        )
        if claim.config_value is None:
            if Strategy.objects.filter(strategy_name=params["strategy_name"]).exists():
                raise serializers.ValidationError(gettext("同名策略没有初始化归属，禁止自动认领"))
            return claim, None
        if type(claim.config_value) is not int or claim.config_value <= 0:
            raise serializers.ValidationError(gettext("初始化策略 ID 记录无效，禁止重新认领"))
        existing = Strategy.objects.filter(
            strategy_id=claim.config_value,
            namespace=params["namespace"],
            strategy_type=StrategyType.RULE,
            source=StrategySource.SYSTEM,
        ).first()
        if existing is None:
            raise serializers.ValidationError(gettext("已登记的初始化策略归属不匹配，禁止替换"))
        return claim, existing

    def perform_request(self, validated_request_data):
        for_init = INIT_STRATEGY_REQUEST.get() is self
        if for_init:
            # 立即消费能力，控制器或校验后续触发的普通创建不能继承初始化归属。
            INIT_STRATEGY_REQUEST.set(None)
        else:
            require_platform_strategy_permission(validated_request_data.get("binding_type"))
        validated_request_data.pop("_uses_collector_log", None)
        strategy_type = validated_request_data.get("strategy_type")
        scene_id = validated_request_data.pop("scene_id", None)
        # 草稿：完整配置仅落库，不部署
        is_draft = validated_request_data.pop("is_draft", False)
        if for_init and (
            is_draft
            or strategy_type != StrategyType.RULE
            or validated_request_data.get("source") != StrategySource.SYSTEM
        ):
            raise serializers.ValidationError(gettext("初始化只能登记正式的系统规则策略"))
        if not is_draft:
            self._check_source_type(validated_request_data)
        with transaction.atomic():
            claim = None
            if for_init:
                claim, existing = self._lock_init_claim(validated_request_data)
                if existing is not None:
                    return existing
            # pop tag
            tag_names = validated_request_data.pop("tags", [])
            # 绑定类型：全局（platform_binding）/ 场景（scene_binding）。
            binding_type = validated_request_data.pop("binding_type", None)
            # 取出规则数据
            rules_data = validated_request_data.pop("rules", None)
            dispatch_rules_data = validated_request_data.pop("dispatch_rules", None)
            # save strategy
            strategy: Strategy = Strategy.objects.create(**validated_request_data)
            # 全局策略
            if binding_type == BindingType.PLATFORM_BINDING:
                # 草稿策略暂不创建ResourceBinding记录，避免绑定完整性校验失败
                if not is_draft:
                    ResourceBinding.objects.create(
                        resource_type=ResourceVisibilityType.STRATEGY,
                        resource_id=str(strategy.strategy_id),
                        binding_type=BindingType.PLATFORM_BINDING,
                        visibility_type=VisibilityScope.SPECIFIC_SCENES,
                    )
            else:
                # 场景策略（草稿也创建）
                BindingMetadataHelper.create_resource_binding(
                    resource_id=str(strategy.strategy_id),
                    resource_type=ResourceVisibilityType.STRATEGY,
                    scene_id=scene_id,
                )
            # save strategy tag
            self._save_tags(strategy_id=strategy.strategy_id, tag_names=tag_names)
            self._save_strategy_tools(strategy, validated_request_data)
            # 同步发现规则 / 分派规则子表（草稿免业务校验，规则名兜底去重）
            if rules_data is not None:
                if is_draft and rules_data:
                    self._dedupe_rule_names(rules_data)
                self._sync_strategy_rules(strategy, rules_data)
            if dispatch_rules_data is not None:
                if is_draft and dispatch_rules_data:
                    self._dedupe_rule_names(dispatch_rules_data)
                self._sync_dispatch_rules(strategy, dispatch_rules_data)
            # 全局策略可见场景派生自分派规则，需在规则落库后同步（草稿跳过：目标场景可能未确定）
            if not is_draft:
                self.sync_platform_binding_scenes(strategy)
            if (
                strategy_type == StrategyType.RULE
                and not is_draft
                and not self.has_sql_override(validated_request_data)
            ):
                strategy.sql = self.build_rule_audit_sql(strategy)
                strategy.save(update_fields=["sql"])
            # 更新enum
            for field_category in [
                'event_basic_field_configs',
                'event_data_field_configs',
                'event_evidence_field_configs',
                'risk_meta_field_config',
            ]:
                for field_config in validated_request_data.get(field_category, []):
                    enum_mappings = field_config.get('enum_mappings')
                    if enum_mappings:
                        self.update_enum_mappings(
                            enum_mappings,
                            strategy.strategy_id,
                            field_config.get('field_name'),
                            field_category,
                        )
            # 草稿置状态
            if is_draft:
                strategy.status = StrategyStatusChoices.DRAFT
                strategy.save(update_fields=["status"])
            # BKSEC 配置预检（草稿不校验）；规则等部署确认 RUNNING 后再激活，
            # 避免策略创建失败时规则提前对风险可见。同步失败则整次创建回滚。
            if not is_draft:
                from services.web.risk.bksec.rules import (
                    prepare_bksec_rule_or_keep_strategy,
                )

                prepare_bksec_rule_or_keep_strategy(strategy)
            if claim is not None:
                claim.config_value = strategy.strategy_id
                claim.save(update_fields=["config_value"])
        # create
        # 本地事务已结束；初始化归属 ID 先于控制器调度落盘，远端失败仍复用该 ID。
        if not is_draft:
            try:
                call_controller(
                    BaseControl.create.__name__,
                    strategy.strategy_id,
                    self.get_base_control_type(strategy_type),
                    bkbase_version=get_bkbase_version(),
                )
            except Exception as err:
                strategy.status = StrategyStatusChoices.START_FAILED
                strategy.status_msg = str(err)
                strategy.save(update_fields=["status", "status_msg"])
                raise err
        # auth
        username = get_request_username()
        if username:
            resource_instance = ResourceEnum.STRATEGY.create_instance(strategy.strategy_id)
            PermissionService(username=username).grant_creator_action(resource_instance)
        # audit
        self.add_audit_instance_to_context(instance=StrategyAuditInstance(strategy))
        # response
        return strategy


class UpdateStrategy(StrategyV2Base):
    name = gettext_lazy("Update Strategy")
    RequestSerializer = UpdateStrategyRequestSerializer
    ResponseSerializer = UpdateStrategyResponseSerializer
    audit_action = ActionEnum.EDIT_STRATEGY

    def perform_request(self, validated_request_data):
        # load strategy
        strategy: Strategy = get_object_or_404(Strategy, strategy_id=validated_request_data.pop("strategy_id", int()))
        require_platform_strategy_permission(get_strategy_binding_type(strategy))
        # 草稿策略可能无平台绑定（草稿期不创建），放行 404
        self.ensure_active_scene_binding_or_404(
            strategy.strategy_id, allow_draft=(strategy.status == StrategyStatusChoices.DRAFT)
        )
        validated_request_data.pop("binding_type", None)
        validated_request_data.pop("scene_id", None)
        # 草稿参数：None=维持现状；true=保存草稿更新；false=提交为正式策略（仅草稿策略可传）
        is_draft = validated_request_data.pop("is_draft", None)
        is_draft_strategy = strategy.status == StrategyStatusChoices.DRAFT
        if is_draft and not is_draft_strategy:
            raise serializers.ValidationError(gettext("草稿仅适用于未提交的策略"))
        # 草稿保存 = 显式 is_draft=True，或策略本身是草稿且未显式提交（is_draft=None 维持现状）
        draft_save = is_draft_strategy and is_draft is not False
        if not draft_save:
            self._check_source_type(validated_request_data)
        # check strategy status
        if strategy.status in [
            StrategyStatusChoices.STARTING,
            StrategyStatusChoices.UPDATING,
            StrategyStatusChoices.STOPPING,
        ]:
            raise StrategyPendingError()
        # 不允许修改策略类型（草稿保存允许变更：草稿期类型未锁定，提交时再锁定）
        if not draft_save and validated_request_data["strategy_type"] != strategy.strategy_type:
            raise StrategyTypeCanNotChange()
        if not draft_save:
            bkbase_flow.ensure_unresolved_edit_not_applying(strategy)
        # save origin data
        instance_origin_data = StrategyInfoSerializer(strategy).data
        # 策略更新和 BKSEC 同步放在同一事务。启用配置同步失败时整次保存回滚，不继续部署。
        # 正式提交时 update_db 不改状态，策略仍是 DRAFT。不显式传启用态的话，同步会把它当成未启用直接返回。
        submitting_draft = is_draft_strategy and is_draft is False
        uses_collector_log = validated_request_data.pop("_uses_collector_log", False)
        if submitting_draft and uses_collector_log and not self.has_sql_override(validated_request_data):
            # 草稿可能保留旧表的 SQL，发布时按已校验的数据源生成。
            validated_request_data["sql"] = None
        with transaction.atomic():
            need_update_remote = self.update_db(
                strategy=strategy, validated_request_data=validated_request_data, draft_save=draft_save
            )
            if not draft_save:
                from services.web.risk.bksec.rules import (
                    prepare_bksec_rule_or_keep_strategy,
                    sync_bksec_rule_or_keep_strategy,
                )

                if strategy.status == StrategyStatusChoices.RUNNING and not need_update_remote:
                    # 已运行且不重建 flow：BKSEC 变更保存后立即同步，无需等待状态检查
                    sync_bksec_rule_or_keep_strategy(strategy, strategy_alive=True)
                elif submitting_draft or need_update_remote:
                    # 部署前只预检，等 check_flow_status 确认 RUNNING 后再激活规则
                    prepare_bksec_rule_or_keep_strategy(strategy)
                else:
                    # 非运行态且不部署：规则必须保持关闭
                    sync_bksec_rule_or_keep_strategy(strategy, strategy_alive=False)
        if is_draft_strategy:
            # 草稿策略：仅落库不部署；提交（is_draft=False）时走创建链路部署（草稿从未部署，无 flow_id）
            if is_draft is False:
                # 草稿保存期跳过了 SQL 生成，提交部署前补齐
                if strategy.strategy_type == StrategyType.RULE and not strategy.sql:
                    strategy.sql = self.build_rule_audit_sql(strategy)
                    strategy.save(update_fields=["sql"])
                try:
                    call_controller(
                        BaseControl.create.__name__,
                        strategy.strategy_id,
                        self.get_base_control_type(strategy.strategy_type),
                        bkbase_version=get_bkbase_version(),
                    )
                except Exception as err:
                    strategy.status = StrategyStatusChoices.START_FAILED
                    strategy.status_msg = str(err)
                    strategy.save(update_fields=["status", "status_msg"])
                    raise err
        # update remote
        elif need_update_remote:
            self.update_remote(strategy)
        # audit
        setattr(strategy, "instance_origin_data", instance_origin_data)
        self.add_audit_instance_to_context(instance=StrategyAuditInstance(strategy))
        # response
        return strategy

    def check_need_update_remote(self, key: str, origin_value: any, new_value: any, strategy: Strategy) -> bool:
        """
        检查当前 key 的值是否需要更新远程服务
        :param key: 字段名
        :param origin_value: 原始值
        :param new_value: 新值
        :return: 是否需要更新远程
        """
        need_update_remote = False
        # 事件基本配置字段需要对指定字段检查
        if key == EVENT_BASIC_CONFIG_FIELD and isinstance(origin_value, list) and isinstance(new_value, list):
            need_update_remote = not all(
                compare_dict_specific_keys(d1, d2, EVENT_BASIC_CONFIG_REMOTE_FIELDS)
                for d1, d2 in zip(
                    sorted(origin_value, key=lambda x: x.get(EVENT_BASIC_CONFIG_SORT_FIELD)),
                    sorted(new_value, key=lambda x: x.get(EVENT_BASIC_CONFIG_SORT_FIELD)),
                )
            )
        # configs 字段规范化比较：缺失的可选 key 与 null 等价，避免误触发 flow 重建
        elif key == "configs" and isinstance(origin_value, dict) and isinstance(new_value, dict):
            optional_keys = {"where", "having"}
            clean_origin = {**{k: None for k in optional_keys}, **origin_value}
            clean_new = {**{k: None for k in optional_keys}, **new_value}
            # 规范化 select 字段，只比较核心字段，忽略展示类字段（如 spec_field_type、property）
            if "select" in clean_origin and "select" in clean_new:
                clean_origin["select"] = [
                    {k: v for k, v in item.items() if k in CONFIGS_SELECT_COMPARE_FIELDS}
                    for item in clean_origin["select"]
                ]
                clean_new["select"] = [
                    {k: v for k, v in item.items() if k in CONFIGS_SELECT_COMPARE_FIELDS}
                    for item in clean_new["select"]
                ]
            if clean_origin != clean_new:
                need_update_remote = True
        # 如果两个值都为空，则不需要更新，避免 None 和 空值 的比较异常
        elif not origin_value and not new_value:
            need_update_remote = False
        # 不同且在远程更新清单中的字段才触发远程flow更新
        elif origin_value != new_value and key in REMOTE_UPDATE_FIELDS:
            need_update_remote = True
        if need_update_remote:
            logger.info(
                "[CheckNeedUpdateRemote]StrategyId: %s, Update Key: %s, Update Value: %s, Origin Value: %s, "
                "Need update remote: %s",
                strategy.strategy_id,
                key,
                origin_value,
                new_value,
                need_update_remote,
            )
        return need_update_remote

    @transaction.atomic()
    def update_db(self, strategy: Strategy, validated_request_data: dict, draft_save: bool = False) -> bool:
        bkbase_flow.lock_strategy_configuration(strategy)
        # 用于控制是否更新真实的监控策略或计算平台Flow
        need_update_remote = False
        has_manual_sql = self.has_sql_override(validated_request_data)
        # pop tag
        tag_names = validated_request_data.pop("tags", [])
        rules_data = validated_request_data.pop("rules", None)
        dispatch_rules_data = validated_request_data.pop("dispatch_rules", None)
        # 计算更新前hash摘要
        origin_rules_digest = self.calc_rules_digest(strategy)
        # check control（草稿跳过：允许未选定控件）
        if (
            not draft_save
            and validated_request_data["strategy_type"] == StrategyType.MODEL
            and strategy.control_id != validated_request_data["control_id"]
        ):
            raise ControlChangeError()
        # 捕获切换前的策略类型（setattr 会覆盖 strategy.strategy_type，需提前记录）
        original_type = strategy.strategy_type
        # save strategy
        for key, val in validated_request_data.items():
            inst_val = getattr(strategy, key, Empty())
            # 不同且不在本地更新清单中的字段才触发远程flow更新
            if self.check_need_update_remote(key, inst_val, val, strategy):
                need_update_remote = True
            setattr(strategy, key, val)
        strategy.save(update_fields=validated_request_data.keys())

        # 草稿切换策略类型：清理旧类型专属子表/字段，避免残留脏数据
        new_type = validated_request_data.get("strategy_type")
        if draft_save and new_type and new_type != original_type:
            # 联表信息两型均可能残留，切换时统一置空（RULE 的 LINK_TABLE 会由前端重新写入）
            strategy.link_table_uid = None
            strategy.link_table_version = None
            if original_type == StrategyType.RULE:
                # 离开 RULE 型：软删全部发现规则、清空规则专属字段
                StrategyV2Base._soft_delete_rules(list(strategy.rules.filter(is_deleted=False)))
                strategy.sql = None
                strategy.event_basic_field_configs = []
            else:
                # 离开 MODEL 型：清空模型控制信息（control 字段为 MODEL 专属，RULE 型不需要）
                strategy.control_id = None
                strategy.control_version = None
                strategy.configs = {}
            strategy.save(
                update_fields=[
                    "link_table_uid",
                    "link_table_version",
                    "sql",
                    "event_basic_field_configs",
                    "control_id",
                    "control_version",
                    "configs",
                ]
            )

        # 同步发现规则子表 + 摘要比较：规则集（含顺序/条件）变化 = SQL 变化 -> 触发 flow 重建
        if rules_data is not None:
            if draft_save and rules_data:
                self._dedupe_rule_names(rules_data)
            self._sync_strategy_rules(strategy, rules_data)
            new_rules_digest = self.calc_rules_digest(strategy)
            if new_rules_digest != origin_rules_digest:
                need_update_remote = True
        # 同步分派规则子表 + 全局策略可见场景派生同步（可见性 = 分派规则目标场景并集）；
        # 场景策略在 sync 内部直接跳过；草稿保存跳过派生（目标场景未确定），提交时补
        if dispatch_rules_data is not None:
            if draft_save and dispatch_rules_data:
                self._dedupe_rule_names(dispatch_rules_data)
            self._sync_dispatch_rules(strategy, dispatch_rules_data)
            if not draft_save:
                self.sync_platform_binding_scenes(strategy)
        # save strategy tag
        self._save_tags(strategy_id=strategy.strategy_id, tag_names=tag_names)
        self._save_strategy_tools(strategy, validated_request_data)
        # update rule audit sql（草稿保存跳过生成：配置可能未成型；提交时在 perform_request 补齐）
        if not draft_save and need_update_remote and strategy.strategy_type == StrategyType.RULE and not has_manual_sql:
            strategy.sql = self.build_rule_audit_sql(strategy)
            strategy.save(update_fields=["sql"])
        # 更新enum
        for field_category in [
            'event_basic_field_configs',
            'event_data_field_configs',
            'event_evidence_field_configs',
            'risk_meta_field_config',
        ]:
            for field_config in validated_request_data.get(field_category, []):
                enum_mappings = field_config.get('enum_mappings')
                if enum_mappings:
                    self.update_enum_mappings(
                        enum_mappings,
                        strategy.strategy_id,
                        field_config.get('field_name'),
                        field_category,
                    )
        bkbase_flow.reserve_configuration_update(strategy, need_update_remote, draft_save)
        # return
        return need_update_remote

    def update_remote(self, strategy: Strategy) -> None:
        if not bkbase_flow.prepare_controller_update(strategy, StrategyStatusChoices.UPDATING):
            strategy.status = StrategyStatusChoices.UPDATING
            strategy.save(update_fields=["status"])
        try:
            call_controller(
                BaseControl.update.__name__,
                strategy.strategy_id,
                self.get_base_control_type(strategy.strategy_type),
                bkbase_version=get_bkbase_version(),
            )
        except BKBaseFlowOperationPending:
            raise
        except Exception as err:
            strategy.status = StrategyStatusChoices.UPDATE_FAILED
            strategy.status_msg = str(err)
            strategy.save(update_fields=["status", "status_msg"])
            raise err


class DeleteStrategy(StrategyV2Base):
    name = gettext_lazy("Delete Strategy")
    audit_action = ActionEnum.DELETE_STRATEGY

    def perform_request(self, validated_request_data):
        strategy = get_object_or_404(Strategy, strategy_id=validated_request_data["strategy_id"])
        require_platform_strategy_permission(get_strategy_binding_type(strategy))
        if not bkbase_flow.uses_v4_delete() or not bkbase_flow.uses_v4_delete(strategy):
            return self._perform_request_legacy(validated_request_data, strategy)
        self.ensure_active_scene_binding_or_404(
            strategy.strategy_id, allow_draft=(strategy.status == StrategyStatusChoices.DRAFT)
        )
        operation_id = bkbase_flow.reserve_strategy_delete(strategy)
        operation = strategy.backend_data["bkbase_v4"]["delete_operation"]
        if not operation.get("local_only"):
            call_controller(
                BaseControl.delete.__name__,
                strategy.strategy_id,
                self.get_base_control_type(strategy.strategy_type),
                bkbase_version=get_bkbase_version(),
            )
        with bkbase_flow.finish_strategy_delete(strategy, operation_id) as current:
            self.ensure_active_scene_binding_or_404(
                current.strategy_id, allow_draft=(current.status == StrategyStatusChoices.DRAFT)
            )
            self._delete_local(current)

    def _delete_local(self, strategy):
        """已确认停止声明的V4策略沿原顺序级联本地数据。"""
        StrategyTag.objects.filter(strategy_id=strategy.strategy_id).delete()
        StrategyTool.objects.filter(strategy=strategy).delete()
        self._soft_delete_rules(list(strategy.rules.filter(is_deleted=False)))
        self._soft_delete_rules(list(strategy.dispatch_rules.filter(is_deleted=False)))
        self.add_audit_instance_to_context(instance=StrategyAuditInstance(strategy))
        strategy.delete()
        BindingMetadataHelper.delete_resource_binding(
            resource_id=str(strategy.strategy_id),
            resource_type=ResourceVisibilityType.STRATEGY,
        )
        self.delete_enum_mappings(strategy_id=strategy.strategy_id)

    @transaction.atomic()
    def _perform_request_legacy(self, validated_request_data, strategy):
        # 草稿策略可能无平台绑定（草稿期不创建），放行 404
        self.ensure_active_scene_binding_or_404(
            strategy.strategy_id, allow_draft=(strategy.status == StrategyStatusChoices.DRAFT)
        )
        # delete tags
        StrategyTag.objects.filter(strategy_id=validated_request_data["strategy_id"]).delete()
        StrategyTool.objects.filter(strategy=strategy).delete()
        # 级联软删规则子表（重命名释放唯一约束），避免残留孤儿规则
        self._soft_delete_rules(list(strategy.rules.filter(is_deleted=False)))
        self._soft_delete_rules(list(strategy.dispatch_rules.filter(is_deleted=False)))
        # delete
        # 草稿未部署，无远端资源可删，本地删除即可
        if strategy.status != StrategyStatusChoices.DRAFT:
            try:
                call_controller(
                    BaseControl.delete.__name__,
                    validated_request_data["strategy_id"],
                    self.get_base_control_type(strategy.strategy_type),
                    bkbase_version=get_bkbase_version(),
                )
            except Exception as err:
                strategy.status = StrategyStatusChoices.DELETE_FAILED
                strategy.status_msg = str(err)
                strategy.save(update_fields=["status", "status_msg"])
                raise err
        # delete strategy
        self.add_audit_instance_to_context(instance=StrategyAuditInstance(strategy))
        # 停用策略的 BKSEC 自动发单规则（保留历史版本供在途风险单走完）
        from services.web.risk.bksec.rules import sync_bksec_rule

        sync_bksec_rule(strategy, strategy_alive=False)
        strategy.delete()
        BindingMetadataHelper.delete_resource_binding(
            resource_id=str(strategy.strategy_id),
            resource_type=ResourceVisibilityType.STRATEGY,
        )
        self.delete_enum_mappings(strategy_id=strategy.strategy_id)


class ListStrategy(StrategyV2Base):
    name = gettext_lazy("List Strategy")
    RequestSerializer = ListStrategyRequestSerializer
    ResponseSerializer = ListStrategyResponseSerializer
    many_response_data = True
    audit_action = ActionEnum.LIST_STRATEGY

    def perform_request(self, validated_request_data):
        # 场景/系统过滤
        scene_id = validated_request_data.pop("scene_id", None)
        system_id = validated_request_data.pop("system_id", None)
        # 绑定类型筛选（platform_binding=平台视角仅全局策略；scene_binding=仅场景策略；不传+scene_id=并集）
        binding_type = validated_request_data.pop("binding_type", None) or None
        # 校验：binding_type=scene_binding 时必须传 scene_id
        if binding_type == BindingType.SCENE_BINDING and not scene_id:
            raise serializers.ValidationError(gettext("binding_type=scene_binding 时必须传 scene_id 参数"))
        # 排序字段
        order_field = validated_request_data.get("order_field") or "-strategy_id"
        # init queryset
        # 策略关联风险起始时间
        strategy_risk_start_time = timezone.now() - datetime.timedelta(days=STRATEGY_RISK_DEFAULT_INTERVAL)
        # init queryset
        risk_count_subquery = (
            Risk.objects.filter(strategy_id=OuterRef('strategy_id'), event_time__gte=strategy_risk_start_time)
            .values('strategy_id')
            .annotate(count=Count('*'))
            .values('count')
        )

        queryset: QuerySet[Strategy] = (
            Strategy.objects.filter(
                namespace=validated_request_data["namespace"],
            )
            .annotate(risk_count=Subquery(risk_count_subquery, output_field=IntegerField()))
            .prefetch_related("tools")
        )
        queryset = queryset.exclude(source=StrategySource.SYSTEM)
        # CompositeScopeFilter：binding_type + scene_id/system_id 组合过滤
        # 当三个参数都为空时，返回所有策略（不做过滤）
        if binding_type == BindingType.PLATFORM_BINDING and not (scene_id or system_id):
            platform_resource_ids = set(
                ResourceBinding.objects.filter(
                    resource_type=ResourceVisibilityType.STRATEGY,
                    binding_type=BindingType.PLATFORM_BINDING,
                ).values_list("resource_id", flat=True)
            )
            # 全局草稿在列表中可见：草稿期未创建平台绑定；
            # 场景草稿已有场景绑定（场景列表可见），需排除，避免泄漏进平台视角列表
            scene_bound_resource_ids = set(
                ResourceBindingScene.objects.filter(
                    binding__resource_type=ResourceVisibilityType.STRATEGY,
                    binding__binding_type=BindingType.SCENE_BINDING,
                ).values_list("binding__resource_id", flat=True)
            )
            draft_resource_ids = {
                str(s.strategy_id)
                for s in Strategy.objects.filter(
                    namespace=validated_request_data["namespace"], status=StrategyStatusChoices.DRAFT
                )
                if str(s.strategy_id) not in scene_bound_resource_ids
            }
            queryset = queryset.filter(strategy_id__in=platform_resource_ids | draft_resource_ids)
        elif binding_type or scene_id or system_id:
            queryset = CompositeScopeFilter.filter_queryset(
                queryset=queryset,
                binding_type=binding_type,
                scene_id=scene_id,
                system_id=system_id,
                resource_type=ResourceVisibilityType.STRATEGY,
                pk_field="strategy_id",
            )
        # 按分派场景过滤（仅全局策略）
        dispatch_scene_id = validated_request_data.pop("dispatch_scene_id", None)
        if dispatch_scene_id is not None:
            platform_ids = CompositeScopeFilter._get_visible_platform_ids(
                resource_type=ResourceVisibilityType.STRATEGY,
                scene_id=dispatch_scene_id,
            )
            queryset = queryset.filter(strategy_id__in=platform_ids)
        # 按更新人过滤
        updated_by = validated_request_data.pop("updated_by", None)
        if updated_by:
            queryset = queryset.filter(updated_by=updated_by)
        # 排序
        queryset = queryset.order_by(order_field)

        # 特殊筛选
        if HAS_UPDATE_TAG_ID in validated_request_data.get("tag", []):
            validated_request_data["tag"] = [t for t in validated_request_data["tag"] if t != HAS_UPDATE_TAG_ID]
            queryset = queryset.filter(
                strategy_id__in=[s.strategy_id for s in resource.strategy_v2.list_has_update_strategy()]
            )
        if NO_TAG_ID in validated_request_data.get("tag", []):
            validated_request_data["tag"] = [t for t in validated_request_data["tag"] if t != NO_TAG_ID]
            queryset = queryset.exclude(strategy_id__in=StrategyTag.objects.values_list("strategy_id").distinct())
        # tag filter
        if validated_request_data.get("tag"):
            # tag 筛选
            strategy_ids = StrategyTag.objects.filter(tag_id__in=validated_request_data["tag"]).values("strategy_id")
            queryset = queryset.filter(strategy_id__in=strategy_ids)
        # exact filter
        for key in ["strategy_id", "status", "strategy_type", "link_table_uid"]:
            if validated_request_data.get(key):
                queryset = queryset.filter(**{f"{key}__in": validated_request_data[key]})
        # fuzzy filter
        for key in ["strategy_name"]:
            if validated_request_data.get(key):
                q = Q()
                for item in validated_request_data[key]:
                    q |= Q(**{f"{key}__icontains": item})
                queryset = queryset.filter(q)
        # report_status filter
        if validated_request_data.get("report_status"):
            report_status_q = Q()
            for status in validated_request_data["report_status"]:
                if status == StrategyReportStatus.AUTO.value:
                    # 自动生成: report_enabled=True 且 report_auto_render=True
                    report_status_q |= Q(report_enabled=True, report_auto_render=True)
                elif status == StrategyReportStatus.MANUAL.value:
                    # 手动生成: report_enabled=True 且 report_auto_render=False
                    report_status_q |= Q(report_enabled=True, report_auto_render=False)
                elif status == StrategyReportStatus.DISABLED.value:
                    # 未开启: report_enabled=False
                    report_status_q |= Q(report_enabled=False)
            queryset = queryset.filter(report_status_q)
        # bksec_enabled filter（多选：true/false 任一命中即返回）
        bksec_enabled = validated_request_data.pop("bksec_enabled", None) or []
        if bksec_enabled:
            bksec_enabled_q = Q()
            for value in bksec_enabled:
                if str(value).strip().lower() == "true":
                    bksec_enabled_q |= Q(bksec_config__enabled=True)
                else:
                    # 未配置（bksec_config 无 enabled 键）时 JSON_EXTRACT 为 NULL，
                    # 等值匹配与 exclude 都会漏掉这类策略，需显式补 isnull 分支
                    bksec_enabled_q |= Q(bksec_config__enabled=False) | Q(bksec_config__enabled__isnull=True)
            queryset = queryset.filter(bksec_enabled_q)

        # 预加载策略标签，避免N+1查询
        queryset = queryset.prefetch_related(
            models.Prefetch(
                'tags',  # 使用StrategyTag的related_name
                queryset=StrategyTag.objects.select_related('tag'),
                to_attr='prefetched_tags',
            )
        )
        # 批量回填绑定与可见范围（全局策略展示 binding/visibility）
        self.attach_binding_visibility(list(queryset))
        # 批量回填全局策略的各场景的风险数
        self.attach_scene_risk_counts(list(queryset), strategy_risk_start_time, scene_id=scene_id)

        # response
        return queryset


class ListStrategyAll(StrategyV2Base):
    name = gettext_lazy("List All Strategy")
    RequestSerializer = ListStrategyAllRequestSerializer

    @staticmethod
    def filter_queryset_by_scope_relation(queryset, validated_request_data: dict):
        """
        按 scope 关联关系过滤策略

            - 都不传：返回全部策略（全局+场景）
            - scope_type + scope_id：scene/cross_scene 展开为 scene_id 列表，system/cross_system 展开为 system_id 列表
            - 无 scope + binding_type：按 binding_type 过滤（platform_binding=全局策略，scene_binding=全部场景策略）
        """
        from services.web.common.constants import ScopeType

        scope_type = validated_request_data.get("scope_type")
        binding_type = validated_request_data.get("binding_type") or None
        scope_id = validated_request_data.get("scope_id")
        # 校验：scope_type=scene 时必须传 scope_id
        if scope_type == ScopeType.SCENE and not scope_id:
            raise serializers.ValidationError(gettext("scope_type=scene 时必须传 scope_id 参数"))
        if not scope_type:
            # 无 scope 时按 binding_type 过滤；不传返回全部策略
            if not binding_type:
                return queryset
            strategy_ids = ResourceBinding.objects.filter(
                resource_type=ResourceVisibilityType.STRATEGY,
                binding_type=binding_type,
            ).values_list("resource_id", flat=True)
            if binding_type == BindingType.SCENE_BINDING:
                # 场景级绑定需排除已软删场景的关联
                strategy_ids = ResourceBindingScene.objects.filter(
                    binding__resource_type=ResourceVisibilityType.STRATEGY,
                    binding__binding_type=BindingType.SCENE_BINDING,
                    scene__is_deleted=False,
                ).values_list("binding__resource_id", flat=True)
            return queryset.filter(strategy_id__in=strategy_ids)
        # scope 视角：展开为 scene/system ID 列表后走组合过滤
        scene_ids: List[int] = []
        system_ids: List[str] = []
        if scope_type == ScopeType.SCENE:
            scene_ids = [int(scope_id)]
        elif scope_type == ScopeType.CROSS_SCENE:
            scene_ids = list(Scene.objects.filter(is_deleted=False).values_list("scene_id", flat=True))
        elif scope_type == ScopeType.SYSTEM:
            system_ids = [str(scope_id)]
        elif scope_type == ScopeType.CROSS_SYSTEM:
            system_ids = list(System.objects.values_list("system_id", flat=True))
        return CompositeScopeFilter.filter_queryset(
            queryset=queryset,
            binding_type=binding_type,
            scene_id=scene_ids,
            system_id=system_ids,
            resource_type=ResourceVisibilityType.STRATEGY,
            pk_field="strategy_id",
        )

    def perform_request(self, validated_request_data):
        strategies: QuerySet[Strategy] = Strategy.objects.filter(is_deleted=False).exclude(source=StrategySource.SYSTEM)
        strategies = self.filter_queryset_by_scope_relation(strategies, validated_request_data)
        data = [{"label": s.strategy_name, "value": s.strategy_id} for s in strategies]
        data.sort(key=lambda s: s["label"])
        return data


class GetStrategyEnumMappingByCollectionKeys(StrategyV2Base):
    """
    获取某个策略的某个集合中的某个枚举值的信息。可以一次性获取多个不同集合中的多个枚举值的信息。
    请求：
    ```
        {
            "collection_keys": [
                {"collection_id": "status_collection_112233", "key": "1"},
                {"collection_id": "user_collection_112233", "key": "2"},
            ],
            "related_type": "strategy",
            "related_object_id": 1 # 策略ID
        }
    ```
    响应：
    ```
    [{"collection_id":"status_collection_112233","key": "1", "name": "未处理"},
    {"collection_id":"user_collection_112233","key": "2", "name": "张三"}]
    ```

    可选权限上下文（调用方透传）：
    - caller_resource_type：调用方资源类型（当前支持：risk）
    - caller_resource_id：调用方资源ID（如风险ID）
    行为：若提供且鉴权通过，则基于调用方上下文放行（跳过原有权限）；若鉴权失败，返回标准权限异常。
    """

    name = gettext_lazy("获取某个策略的某个集合中的某个枚举值的信息")
    RequestSerializer = EnumMappingByCollectionKeysWithCallerSerializer
    ResponseSerializer = EnumMappingSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        # 特殊权限分支：当来自调用方上下文（目前支持 risk）时，校验其权限
        validated_request_data["related_type"] = EnumMappingRelatedType.STRATEGY.value

        validated_request_data["current_type"] = CurrentType.STRATEGY.value
        validated_request_data["current_object_id"] = validated_request_data["related_object_id"]
        assert_caller_context_permission(
            validated_request_data,
            get_request_username(),
            f'策略:{validated_request_data["related_object_id"]}',
        )

        return resource.meta.get_enum_mapping_by_collection_keys(**validated_request_data)


class GetStrategyEnumMappingByCollection(StrategyV2Base):
    """
    获取某个策略的某个集合中的所有枚举值的信息。
    请求：
    ```
    {
        "collection_id": "status_collection_112233",
        "related_type": "strategy",
        "related_object_id": 1
    }
    ```
    响应：
    ```
    [{"collection_id":"status_collection_112233","key": "1", "name": "未处理"},
    {"collection_id":"status_collection_112233","key": "2", "name": "已处理"}]
    ```

    可选权限上下文（调用方透传）：
    - caller_resource_type：调用方资源类型（当前支持：risk）
    - caller_resource_id：调用方资源ID（如风险ID）
    行为：若提供且鉴权通过，则基于调用方上下文放行（跳过原有权限）；若鉴权失败，返回标准权限异常。
    """

    name = gettext_lazy("获取某个策略的某个集合中的所有枚举值的信息")
    RequestSerializer = EnumMappingByCollectionWithCallerSerializer
    ResponseSerializer = EnumMappingSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        validated_request_data["related_type"] = EnumMappingRelatedType.STRATEGY.value

        # 特殊权限分支：当来自调用方上下文（目前支持 risk）时，校验其权限
        validated_request_data["current_type"] = CurrentType.STRATEGY.value
        validated_request_data["current_object_id"] = validated_request_data["related_object_id"]
        assert_caller_context_permission(
            validated_request_data,
            get_request_username(),
            f'策略:{validated_request_data["related_object_id"]}',
        )

        return resource.meta.get_enum_mapping_by_collection(**validated_request_data)


class ToggleStrategy(StrategyV2Base):
    name = gettext_lazy("Toggle Strategy")
    RequestSerializer = ToggleStrategyRequestSerializer
    audit_action = ActionEnum.EDIT_STRATEGY

    def perform_request(self, validated_request_data):
        strategy = get_object_or_404(Strategy, strategy_id=validated_request_data["strategy_id"])
        require_platform_strategy_permission(get_strategy_binding_type(strategy))
        # 草稿策略可能无平台绑定（草稿期不创建），放行 404
        self.ensure_active_scene_binding_or_404(
            strategy.strategy_id, allow_draft=(strategy.status == StrategyStatusChoices.DRAFT)
        )
        # 草稿未部署，无启停语义
        if strategy.status == StrategyStatusChoices.DRAFT:
            raise serializers.ValidationError(gettext("草稿策略未部署，不支持启停操作"))
        self.add_audit_instance_to_context(instance=StrategyAuditInstance(strategy))
        controller_cls = self.get_base_control_type(strategy.strategy_type)
        # 更新处理人
        strategy.updated_by = get_request_username()
        strategy.save(update_fields=["updated_by"])
        from services.web.risk.bksec.rules import (
            BkSecPluginSyncError,
            prepare_bksec_rule_for_enable,
            sync_bksec_rule,
        )

        if validated_request_data["toggle"]:
            # 先做发单配置预检（插件同步失败时直接拒绝，策略保持关闭），但不落规则。
            # 规则由状态检查在策略确认 RUNNING 后激活，避免控制器尚未启动成功时规则已对风险可见。
            try:
                prepare_bksec_rule_for_enable(strategy)
            except BkSecPluginSyncError as err:
                logger.error(
                    "[ToggleStrategy] Plugin config sync failed, strategy_id=%s diagnosis=%s",
                    strategy.strategy_id,
                    err.diagnosis,
                )
                raise serializers.ValidationError(gettext("策略未启用，BKSEC 工单配置同步失败：%s") % err)
            try:
                call_controller(
                    BaseControl.enable.__name__,
                    strategy.strategy_id,
                    controller_cls,
                    bkbase_version=get_bkbase_version(),
                )
            except Exception:
                # 控制器启用失败（如 get_flow_deploy_data 超时）：规则尚未激活，仍补偿关闭，
                # 兜住策略原本已有启用规则的场景。补偿失败只记日志，不遮蔽原异常。
                try:
                    sync_bksec_rule(strategy, strategy_alive=False)
                except Exception:
                    logger.exception(
                        "[ToggleStrategy] Rollback bksec rule failed, strategy_id=%s", strategy.strategy_id
                    )
                raise
        else:
            call_controller(
                BaseControl.disabled.__name__, strategy.strategy_id, controller_cls, bkbase_version=get_bkbase_version()
            )
            sync_bksec_rule(strategy, strategy_alive=False)


class RetryStrategy(StrategyV2Base):
    name = gettext_lazy("Retry Strategy")
    RequestSerializer = RetryStrategyRequestSerializer

    def perform_request(self, validated_request_data):
        # load strategy
        strategy = get_object_or_404(Strategy, strategy_id=validated_request_data["strategy_id"])
        require_platform_strategy_permission(get_strategy_binding_type(strategy))
        # 草稿策略可能无平台绑定（草稿期不创建），放行 404
        self.ensure_active_scene_binding_or_404(
            strategy.strategy_id, allow_draft=(strategy.status == StrategyStatusChoices.DRAFT)
        )
        # 草稿未部署无远端资源，无重试语义
        if strategy.status == StrategyStatusChoices.DRAFT:
            raise serializers.ValidationError(gettext("草稿策略未部署，无需重试；请在编辑页提交部署"))
        return self.retry_existing(strategy)

    def retry_existing(self, strategy: Strategy, *, allow_create: bool = True) -> None:
        """复用已有策略重试；初始化只恢复原 Flow，公开入口保留原创建回退语义。"""
        if (allow_create and bkbase_flow.retry_unresolved_edit(strategy)) or bkbase_flow.retry_failed_pure(strategy):
            strategy.updated_by = get_request_username()
            strategy.save(update_fields=["updated_by"])
            return
        if not allow_create:
            if get_bkbase_version() == BKBaseVersion.V4:
                can_rebuild_missing = getattr(
                    strategy, "_bkbase_missing_create_expected", None
                ) is not None and bkbase_flow.flow_operation.pending_create(strategy)
                if not can_rebuild_missing:
                    raise BKBaseResourceMappingError(message="初始化策略的原 Flow 尚无可安全恢复的失败证据，禁止改图或重新创建")
            elif not (strategy.backend_data or {}).get("flow_id"):
                raise BKBaseResourceMappingError(message="初始化策略缺少已存在的 V3 flow_id，禁止重新创建")
        # try update
        controller_cls = self.get_base_control_type(strategy.strategy_type)
        need_update = strategy.backend_data and (strategy.backend_data.get("id") or bkbase_flow.has_flow(strategy))
        bkbase_flow.prepare_controller_update(
            strategy, StrategyStatusChoices.UPDATING if need_update else StrategyStatusChoices.STARTING
        )
        # 更新处理人
        strategy.updated_by = get_request_username()
        strategy.save(update_fields=["updated_by"])
        func_name = BaseControl.update.__name__ if need_update else BaseControl.create.__name__
        try:
            call_controller(func_name, strategy.strategy_id, controller_cls, bkbase_version=get_bkbase_version())
        except BKBaseFlowOperationPending:
            raise
        except Exception as err:
            strategy.status = StrategyStatusChoices.FAILED
            strategy.status_msg = str(err)
            strategy.save(update_fields=["status", "status_msg"])
            raise err


class StrategyJudge:
    """
    抽象基类，定义判断策略接口
    """

    def judge(self, strategy) -> bool:
        raise NotImplementedError


class ControlVersionJudge(StrategyJudge):
    """
    判断控制版本是否需要更新
    """

    @cached_property
    def controls(self) -> dict:
        # load last control versions
        all_controls = resource.analyze.control()
        controls = {}
        # 获取每个版本的最新版本
        for cv in all_controls:
            if cv["control_id"] not in controls.keys():
                controls[cv["control_id"]] = cv["versions"][0]["control_version"]
        return controls

    def judge(self, strategy) -> bool:
        if any(
            [
                strategy.strategy_type != StrategyType.MODEL.value,
                not strategy.control_id,
                not strategy.control_version,
            ]
        ):
            return False
        return self.controls.get(strategy.control_id, strategy.control_version) > strategy.control_version


class LinkTableVersionJudge(StrategyJudge):
    """
    判断联表版本是否需要更新
    """

    @cached_property
    def link_tables(self) -> dict:
        # 获取最新版本的联表
        return {
            link_table.uid: link_table.version
            for link_table in list(LinkTable.list_max_version_link_table().only("uid", "version"))
        }

    def judge(self, strategy) -> bool:
        if any(
            [
                strategy.strategy_type != StrategyType.RULE.value,
                not strategy.link_table_uid,
                not strategy.link_table_version,
            ]
        ):
            return False
        return self.link_tables.get(strategy.link_table_uid, 0) > strategy.link_table_version


class CompositeJudge(StrategyJudge):
    """
    组合多个判断策略
    """

    def __init__(self, *judges: StrategyJudge):
        self.judges = judges

    def judge(self, strategy) -> bool:
        return any(judge.judge(strategy) for judge in self.judges)

    def batch_judge(self, strategies: List[Strategy]) -> List[Strategy]:
        return [s for s in strategies if self.judge(s)]


class ListHasUpdateStrategy(StrategyV2Base):
    name = gettext_lazy("List Has Update Strategy")
    audit_action = ActionEnum.LIST_STRATEGY

    def perform_request(self, validated_request_data):
        # 获取所有策略
        all_strategies: List[Strategy] = list(Strategy.objects.all().defer("configs"))
        # 判断需要更新的数量
        composite_judge = CompositeJudge(
            ControlVersionJudge(),
            LinkTableVersionJudge(),
        )
        return composite_judge.batch_judge(all_strategies)


class ListStrategyTags(StrategyV2Base):
    name = gettext_lazy("List Strategy Tags")
    RequestSerializer = ListStrategyTagsRequestSerializer
    ResponseSerializer = ListStrategyTagsResponseSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        scene_id = validated_request_data.get("scene_id")
        system_id = validated_request_data.get("system_id")
        binding_type = validated_request_data.get("binding_type") or None
        if not (scene_id or system_id or binding_type):
            # 无任何过滤参数：默认平台视角（仅全局策略的标签聚合）
            binding_type = BindingType.PLATFORM_BINDING
        namespace = settings.DEFAULT_NAMESPACE
        strategies = Strategy.objects.filter(is_deleted=False, namespace=namespace).exclude(
            source=StrategySource.SYSTEM
        )
        if binding_type == BindingType.PLATFORM_BINDING and not (scene_id or system_id):
            # 与 ListStrategy 平台视角保持一致：全局草稿草稿期未创建平台绑定，需显式并入
            platform_resource_ids = set(
                ResourceBinding.objects.filter(
                    resource_type=ResourceVisibilityType.STRATEGY,
                    binding_type=BindingType.PLATFORM_BINDING,
                ).values_list("resource_id", flat=True)
            )
            scene_bound_resource_ids = set(
                ResourceBindingScene.objects.filter(
                    binding__resource_type=ResourceVisibilityType.STRATEGY,
                    binding__binding_type=BindingType.SCENE_BINDING,
                ).values_list("binding__resource_id", flat=True)
            )
            draft_resource_ids = {
                str(strategy.strategy_id)
                for strategy in Strategy.objects.filter(namespace=namespace, status=StrategyStatusChoices.DRAFT)
                if str(strategy.strategy_id) not in scene_bound_resource_ids
            }
            strategies = strategies.filter(strategy_id__in=platform_resource_ids | draft_resource_ids)
        else:
            strategies = CompositeScopeFilter.filter_queryset(
                queryset=strategies,
                binding_type=binding_type,
                scene_id=scene_id,
                system_id=system_id,
                resource_type=ResourceVisibilityType.STRATEGY,
                pk_field="strategy_id",
            )
        strategy_ids = list(strategies.values_list("strategy_id", flat=True))
        # load all tags
        # 以绑定记录 id（最近一次绑定）排序，最后添加的标签排最后
        tag_count = list(
            StrategyTag.objects.filter(strategy_id__in=strategy_ids)
            .values("tag_id")
            .annotate(strategy_count=Count("tag_id"), last_binding_id=Max("id"))
            .order_by("last_binding_id")
        )
        tag_map = {t.tag_id: {"name": t.tag_name} for t in Tag.objects.all()}
        for t in tag_count:
            t.pop("last_binding_id", None)
            t.update({"tag_name": tag_map.get(t["tag_id"], {}).get("name", t["tag_id"])})
        # add has update
        tag_count = [
            {
                "tag_name": str(HAS_UPDATE_TAG_NAME),
                "tag_id": HAS_UPDATE_TAG_ID,
                "strategy_count": len(
                    [
                        item
                        for item in resource.strategy_v2.list_has_update_strategy()
                        if item.strategy_id in strategy_ids
                    ]
                ),
            }
        ] + tag_count
        # response
        return tag_count


class ListStrategyFields(StrategyV2Base):
    name = gettext_lazy("List Strategy Fields")
    RequestSerializer = ListStrategyFieldsRequestSerializer
    ResponseSerializer = ListStrategyFieldsResponseSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        # check permission
        if not ActionPermission(
            actions=[
                ActionEnum.CREATE_STRATEGY,
                ActionEnum.LIST_STRATEGY,
                ActionEnum.EDIT_STRATEGY,
                ActionEnum.DELETE_STRATEGY,
            ]
        ).has_permission(request=get_local_request(), view=self):
            return []
        # load log field
        system_id = validated_request_data.get("system_id")
        action_id = validated_request_data.get("action_id")
        if system_id and action_id:
            data = self.load_action_fields(validated_request_data["namespace"], system_id, action_id)
        else:
            data = self.load_public_fields()
        # sort and response
        data.sort(key=lambda field: (field["priority_index"], field["field_name"]), reverse=True)
        return data

    @classmethod
    def load_action_fields(cls, namespace: str, system_id: str, action_id: str) -> List[dict]:
        data = []
        end_time = datetime.datetime.now()
        start_time = end_time - datetime.timedelta(days=7)
        if FeatureHandler(FeatureTypeChoices.ENABLE_DORIS).check():
            logs = resource.query.collector_search_all(
                namespace=namespace,
                start_time=start_time.strftime(api_settings.DATETIME_FORMAT),
                end_time=end_time.strftime(api_settings.DATETIME_FORMAT),
                page=1,
                page_size=1,
                bind_system_info=False,
                filters=[
                    {
                        "field_name": SYSTEM_ID.field_name,
                        "operator": QueryConditionOperator.INCLUDE.value,
                        "filters": [system_id],
                    },
                    {
                        "field_name": ACTION_ID.field_name,
                        "operator": QueryConditionOperator.INCLUDE.value,
                        "filters": [action_id],
                    },
                ],
            )
        else:
            logs = resource.query.search_all(
                namespace=namespace,
                start_time=start_time.strftime(api_settings.DATETIME_FORMAT),
                end_time=end_time.strftime(api_settings.DATETIME_FORMAT),
                query_string="*",
                sort_list="",
                page=1,
                page_size=1,
                bind_system_info=False,
                system_id=system_id,
                action_id=action_id,
            )
        if logs.get("results", []):
            for key, _ in logs["results"][0].get("extend_data", {}).items():
                data.append(
                    {
                        "field_name": f"{EXTEND_DATA.field_name}.{key}",
                        "description": f"{str(EXTEND_DATA.description)}.{key}",
                        "field_type": PYTHON_TO_ES.get(type(key), type(key)),
                        "priority_index": EXTEND_DATA.priority_index,
                        "is_dimension": False,
                    }
                )
        return data

    def load_public_fields(self) -> List[dict]:
        # load exist fields
        data = [
            {
                "field_name": field.field_name,
                "description": f"{str(field.description)}({field.field_name})",
                "field_type": field.field_type,
                "priority_index": field.priority_index,
                "is_dimension": field.field_type in DIMENSION_FIELD_TYPES,
            }
            for field in STRATEGY_DISPLAY_FIELDS
        ]
        # 没有配置用户信息来源则直接返回
        if not settings.SNAPSHOT_USERINFO_RESOURCE_URL:
            return data
        # load snapshot user info fields
        try:
            schema = api.user_manage.get_snapshot_schema()
        except APIRequestError:
            schema = {}
        for field_name, field_data in schema.items():
            if field_name in SNAPSHOT_USER_INFO_HIDE_FIELDS:
                continue
            data.append(
                {
                    "field_name": "{}.{}".format(SNAPSHOT_USER_INFO.field_name, field_name),
                    "description": "{}.{}({})".format(
                        gettext(
                            DataMap.get_alias(
                                FILED_DISPLAY_NAME_ALIAS_KEY,
                                SNAPSHOT_USER_INFO.field_name,
                                default=SNAPSHOT_USER_INFO.description,
                            )
                        ),
                        gettext(field_data.get("description", field_name)),
                        field_name,
                    ),
                    "field_type": field_data.get("type", ""),
                    "priority_index": SNAPSHOT_USER_INFO.priority_index,
                    "is_dimension": True,
                }
            )
        return data


class GetStrategyFieldValue(StrategyV2Base):
    name = gettext_lazy("Get Strategy Field Value")
    RequestSerializer = GetStrategyFieldValueRequestSerializer
    ResponseSerializer = GetStrategyFieldValueResponseSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        # check permission
        if not ActionPermission(
            actions=[
                ActionEnum.CREATE_STRATEGY,
                ActionEnum.LIST_STRATEGY,
                ActionEnum.EDIT_STRATEGY,
                ActionEnum.DELETE_STRATEGY,
            ]
        ).has_permission(request=get_local_request(), view=self):
            return []
        handler = FieldValueHandler(
            field_name=validated_request_data["field_name"],
            namespace=validated_request_data["namespace"],
            system_id=validated_request_data.get("system_id"),
        )
        return handler.values


class GetStrategyCommon(StrategyV2Base):
    name = gettext_lazy("Get Strategy Common")
    ResponseSerializer = GetStrategyCommonResponseSerializer

    def perform_request(self, validated_request_data):
        return {
            "strategy_operator": choices_to_dict(StrategyOperator, val="value", name="label"),
            "filter_operator": choices_to_dict(FilterOperator, val="value", name="label"),
            "algorithm_operator": choices_to_dict(StrategyAlgorithmOperator, val="value", name="label"),
            "table_type": [{"value": value, "label": str(label)} for value, label in TableType.choices],
            "strategy_status": choices_to_dict(StrategyStatusChoices, val="value", name="label"),
            "offset_unit": choices_to_dict(OffsetUnit, val="value", name="label"),
            "mapping_type": choices_to_dict(MappingType, val="value", name="label"),
            "risk_level": choices_to_dict(RiskLevel, val="value", name="label"),
            "strategy_type": choices_to_dict(StrategyType, val="value", name="label"),
            "link_table_join_type": choices_to_dict(LinkTableJoinType, val="value", name="label"),
            "link_table_table_type": choices_to_dict(LinkTableTableType, val="value", name="label"),
            "rule_audit_aggregate_type": choices_to_dict(RuleAuditAggregateType, val="value", name="label"),
            "rule_audit_field_type": choices_to_dict(RuleAuditFieldType, val="value", name="label"),
            "rule_audit_config_type": choices_to_dict(RuleAuditConfigType, val="value", name="label"),
            "rule_audit_source_type": choices_to_dict(RuleAuditSourceType, val="value", name="label"),
            "rule_audit_condition_operator": choices_to_dict(RuleAuditConditionOperator, val="value", name="label"),
            "rule_audit_where_connector": choices_to_dict(RuleAuditWhereConnector, val="value", name="label"),
        }


class ListTables(StrategyV2Base, CacheResource):
    name = gettext_lazy("List Tables")
    RequestSerializer = ListTablesRequestSerializer
    cache_type = CacheTypeItem(key="ListTables", timeout=60, user_related=True)

    def perform_request(self, validated_request_data):
        return TableHandler(**validated_request_data).list_tables()


class ListTableProjects(StrategyV2Base, CacheResource):
    """懒加载的项目目录；缓存按版本、租户、请求空间、场景和用户隔离。"""

    name = gettext_lazy("BKBase项目目录")
    RequestSerializer = ListTableProjectsRequestSerializer
    many_response_data = True

    class ResponseSerializer(serializers.Serializer):
        label = serializers.CharField()
        value = serializers.CharField()
        namespace = serializers.CharField()
        node_type = serializers.ChoiceField(choices=["project"])
        leaf = serializers.BooleanField()

    def __init__(self, *args, **kwargs):
        self.cache_type = CacheTypeItem(
            key=f"{type(self).__name__}:{bkbase_metadata.metadata_cache_scope()}", timeout=60, user_related=True
        )
        super().__init__(*args, **kwargs)

    def perform_request(self, validated_request_data):
        projects = (
            bkbase_permissions.list_user_projects(include_alias=True)
            if validated_request_data["table_type"] == "MineBizRt"
            else bkbase_permissions.list_projects(include_alias=True)
        )
        return [
            {
                "label": project["label"],
                "value": project["namespace"],
                "namespace": project["namespace"],
                "node_type": "project",
                "leaf": False,
            }
            for project in projects
        ]


class ListProjectTables(ListTableProjects):
    """返回项目可见且输入能力有效的表；未确认的单表不阻断其他候选，也不写完整缓存。"""

    name = gettext_lazy("BKBase项目数据表")
    RequestSerializer = ListProjectTablesRequestSerializer

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 标记必须覆盖UsingCache写入阶段，不能在perform_request返回时提前复位。
        request = self.request
        self.request = bkbase_metadata.candidate_read_scope()(request)
        for mode in ("cached", "refresh", "cacheless"):
            if hasattr(request, mode):
                setattr(self.request, mode, bkbase_metadata.candidate_read_scope()(getattr(request, mode)))

    def cache_write_trigger(self, res):
        """只有所有候选身份和能力读取均可确认时才复用项目结果。"""
        return bkbase_metadata.candidates_complete() and super().cache_write_trigger(res)

    class ResponseSerializer(serializers.Serializer):
        label = serializers.CharField()
        value = serializers.CharField()
        table_id = serializers.CharField()
        namespace = serializers.CharField()
        node_type = serializers.ChoiceField(choices=["table"])
        leaf = serializers.BooleanField()

    def perform_request(self, validated_request_data):
        tables = list_scoped_v4_tables(**validated_request_data)
        return [
            {
                "label": rt["result_table_name"],
                "value": rt["result_table_id"],
                "table_id": rt["result_table_id"],
                "namespace": validated_request_data["bkbase_namespace"],
                "node_type": "table",
                "leaf": True,
            }
            for rt in tables
        ]


class GetScenePermissionTables(StrategyV2Base):
    """获取场景下有权限的数据表"""

    name = gettext_lazy("获取场景下有权限的数据表")
    many_response_data = True

    class RequestSerializer(serializers.Serializer):
        scene_id = serializers.IntegerField(label=gettext_lazy("场景ID"), required=True)
        table_type = serializers.ChoiceField(
            label=gettext_lazy("表类型"),
            choices=[
                (ListTableType.BUILD_ID_ASSET.value, ListTableType.BUILD_ID_ASSET.label),
                (ListTableType.BIZ_RT.value, ListTableType.BIZ_RT.label),
            ],
            required=True,
        )

    class ResponseSerializer(serializers.Serializer):
        """响应序列化器 - 返回场景权限表结构"""

        label = serializers.CharField(label=gettext_lazy("分组标签"))
        value = serializers.CharField(label=gettext_lazy("分组值"))
        children = serializers.ListField(child=serializers.DictField(), label=gettext_lazy("子表列表"))

    def perform_request(self, validated_request_data):
        from services.web.scene.data_filter import SceneDataFilter

        scene_id = validated_request_data["scene_id"]
        table_type = validated_request_data["table_type"]

        # 获取场景关联的数据表ID列表
        scene_table_ids = SceneDataFilter.get_table_ids(scene_id)
        if not scene_table_ids:
            return []

        if get_bkbase_version() == BKBaseVersion.V4:
            tables = list_scoped_v4_tables(
                table_type=table_type,
                namespace=settings.DEFAULT_NAMESPACE,
                result_table_ids=scene_table_ids,
                skip_missing=True,
            )
            if not tables:
                return []
            groups = TableHandler(table_type=table_type, namespace=settings.DEFAULT_NAMESPACE).format_result_tables(
                tables
            )
            return [group for group in groups if group["children"]]

        scene_table_ids_set = set(scene_table_ids)

        # 调用 TableHandler 获取数据的完整表结构
        results = []

        try:
            handler = TableHandler(table_type=table_type, namespace=settings.DEFAULT_NAMESPACE)
            tables = handler.list_tables()
        except Exception:
            return []
        # 过滤出场景关联的表
        for group in tables:
            filtered_children = [
                child for child in group.get("children", []) if child.get("value") in scene_table_ids_set
            ]
            if filtered_children:
                results.append(
                    {
                        "label": group.get("label", ""),
                        "value": group.get("value", ""),
                        "children": filtered_children,
                    }
                )

        return results


class GetRTFields(StrategyV2Base):
    name = gettext_lazy("Get RT Fields")
    RequestSerializer = GetRTFieldsRequestSerializer
    ResponseSerializer = GetRTFieldsResponseSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        fields = bkbase_metadata.get_rt_fields(result_table_id=validated_request_data["table_id"])
        result = enhance_rt_fields(fields, validated_request_data["table_id"])
        return result


class BulkGetRTFields(StrategyV2Base):
    name = gettext_lazy("Bulk Get RT Fields")
    RequestSerializer = BulkGetRTFieldsRequestSerializer
    ResponseSerializer = BulkGetRTFieldsResponseSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        table_ids = validated_request_data["table_ids"]
        bulk_request_params = [{"table_id": table_id} for table_id in table_ids]
        bulk_resp = resource.strategy_v2.get_rt_fields.bulk_request(bulk_request_params)
        return [
            {
                "table_id": params["table_id"],
                "fields": resp,
            }
            for params, resp in zip(bulk_request_params, bulk_resp)
        ]


class GetRTMeta(StrategyV2Base, CacheResource):
    name = gettext_lazy("Get RT Meta")
    RequestSerializer = GetRTMetaRequestSerializer
    cache_type = CacheTypeItem(key="GetRTMeta", timeout=10 * 60, user_related=False)

    def __init__(self, *args, **kwargs):
        """版本和租户改变后不能复用旧元数据，V3保留原缓存键。"""
        scope = bkbase_metadata.metadata_cache_scope()
        if scope:
            self.cache_type = CacheTypeItem(key=f"GetRTMeta:{scope}:project-ref", timeout=10 * 60, user_related=False)
        super().__init__(*args, **kwargs)

    def perform_request(self, validated_request_data):
        """获取数据表完整元信息"""
        result_table_id = validated_request_data["table_id"]
        futures = []

        # 创建一个线程池来并发执行任务
        with ThreadPoolExecutor(max_workers=3) as executor:

            def submit(callback):
                return submit_with_observation_context(executor, callback, result_table_id)

            futures.append(submit(self.get_meta))
            futures.append(submit(self.get_data_manager))
            futures.append(submit(self.get_sensitivity_info))

            # 获取并合并结果
            result = {}
            for future in as_completed(futures):
                result.update(future.result())

        result["formatted_fields"] = enhance_rt_fields(result["fields"], result_table_id)
        return result

    def get_meta(self, result_table_id):
        """获取数据表的元信息。"""
        if get_bkbase_version() == BKBaseVersion.V4:
            context = {**get_bkbase_context(), "_result_table_info": {}}
            ref = bkbase_metadata.get_result_table_ref(context, result_table_id)
            context["rt_namespaces"] = {result_table_id: ref["namespace"]}
            result = bkbase_metadata.get_result_table(
                result_table_id=result_table_id, related=["storages", "fields"], context=context
            )
            return {**result, "bkbase_namespace": ref["namespace"]}
        return bkbase_metadata.get_result_table(result_table_id=result_table_id, related=["storages", "fields"])

    def get_data_manager(self, result_table_id):
        """获取数据表的维护者。"""
        result = {
            'managers': FuncRunner(
                func=bkbase_permissions.get_role_users_list,
                kwargs={"role_id": "result_table.manager", "scope_id": result_table_id},
                max_retry=2,
            ).run(),
            'viewers': FuncRunner(
                func=bkbase_permissions.get_role_users_list,
                kwargs={"role_id": "result_table.viewer", "scope_id": result_table_id},
                max_retry=2,
            ).run(),
        }
        return result

    def get_sensitivity_info(self, result_table_id):
        return {
            "sensitivity_info": bkbase_metadata.get_sensitivity_info_via_dataset(
                data_set_type="result_table", data_set_id=result_table_id
            )
        }


class GetRTLastData(StrategyV2Base):
    name = gettext_lazy("Get RT Last Data")
    RequestSerializer = GetRTLastDataRequestSerializer
    many_response_data = True
    bind_request = True

    def perform_request(self, validated_request_data):
        request = validated_request_data.get("_request")
        system_ids = RTPreviewPermission(request, validated_request_data).authorize()
        return self.get_last_data(validated_request_data["table_id"], validated_request_data["limit"], system_ids)

    def get_last_data(self, result_table_id, limit, system_ids=()):
        rt_info = bkbase_metadata.get_result_table(result_table_id=result_table_id)
        canonical_id = rt_info.get("result_table_id")
        if canonical_id != result_table_id:
            raise PermissionDenied(gettext("无法确认预览结果表的身份"))
        asset = is_asset(rt_info)
        conditions = []
        if not asset:
            today = datetime.datetime.now().strftime("%Y%m%d")
            conditions.append(f"thedate = {today}")
        if system_ids:
            conditions.append(Field(SYSTEM_ID.field_name).isin(system_ids).get_sql())
        where = " WHERE " + " AND ".join(conditions) if conditions else ""
        order = " ORDER BY dteventtimestamp DESC" if not asset else ""
        sql = f"SELECT * FROM {canonical_id}{where}{order} LIMIT {limit}"

        resp = bkbase_query.query_sync(sql=sql, scene="strategy_rt_preview")
        return {"last_data": resp.get("list", [{}])}


class GetStrategyStatus(StrategyV2Base):
    name = gettext_lazy("Get Strategy Status")
    RequestSerializer = GetStrategyStatusRequestSerializer
    audit_action = ActionEnum.LIST_STRATEGY

    def perform_request(self, validated_request_data):
        return {
            s.strategy_id: {"status": s.status, "status_msg": s.status_msg}
            for s in Strategy.objects.filter(strategy_id__in=validated_request_data["strategy_ids"])
        }


class GetEventFieldsConfig(StrategyV2Base):
    name = gettext_lazy("Get Event Info Fields")
    RequestSerializer = GetEventInfoFieldsRequestSerializer
    ResponseSerializer = GetEventInfoFieldsResponseSerializer

    def get_event_basic_field_configs(self, risk: Optional[Risk], has_permission: bool) -> List[EventInfoField]:
        """
        基础字段
        """

        return [
            EventInfoField(
                field_name=field.field_name,
                display_name=str(field.description),
                description=(
                    str(RAW_EVENT_ID_REMARK)
                    if field == EventMappingFields.RAW_EVENT_ID
                    else str(field.property.get("remark", ""))
                ),
                example=preprocess_data(getattr(risk, field.field_name, "")) if risk and has_permission else "",
                is_show=True,
                duplicate_field=False,
            )
            for field in [
                EventMappingFields.RAW_EVENT_ID,
                EventMappingFields.OPERATOR,
                EventMappingFields.EVENT_TIME,
                EventMappingFields.EVENT_SOURCE,
                EventMappingFields.STRATEGY_ID,
                EventMappingFields.EVENT_CONTENT,
                EventMappingFields.EVENT_TYPE,
            ]
        ]

    def get_risk_meta_field_config(
        self, strategy: Optional[Strategy], risk: Optional[Risk], has_permission: bool
    ) -> List[EventInfoField]:
        """
        风险元字段配置（共17项），与 event_basic_field_configs 保持相同数据结构
        """
        return [
            EventInfoField(
                field_name=field.field_name,
                display_name=str(field.description),
                description="",
                example="",
                is_show=True,
                duplicate_field=False,
            )
            for field in RiskMetaFields().fields
        ]

    def get_event_data_field_configs(
        self, strategy: Optional[Strategy], risk: Optional[Risk], has_permission: bool
    ) -> List[EventInfoField]:
        """
        事件数据字段
        合并策略配置的event_data_field_configs和风险中的event_data
        """
        if not strategy:
            return []

        # 收集所有的字段
        field_dict: Dict[str, EventInfoField] = {}

        # 1. 从策略配置中获取字段
        for field in strategy.event_data_field_configs:
            field_dict[field["field_name"]] = EventInfoField(
                field_name=field["field_name"],
                display_name=field.get("display_name", field["field_name"]),
                example="",
                description="",
                is_show=field.get("is_show", True),
                duplicate_field=field.get("duplicate_field", False),
            )

        # 2. 从风险数据中获取字段
        if risk:
            risk_data = risk.event_data or {}
            for key, value in risk_data.items():
                if key not in field_dict:
                    field_dict[key] = EventInfoField(
                        field_name=key,
                        display_name=key,
                        example="",
                        description="",
                        is_show=True,
                        duplicate_field=False,
                    )
                if has_permission:
                    field_dict[key]["example"] = preprocess_data(value)

        return list(field_dict.values())

    def get_event_evidence_field_configs(
        self, strategy: Optional[Strategy], risk: Optional[Risk], has_permission: bool
    ) -> List[EventInfoField]:
        """
        事件证据字段
        合并策略配置的event_evidence_field_configs和风险中的event_evidence
        """
        if not strategy:
            return []

        # 收集所有的字段
        field_dict: Dict[str, EventInfoField] = {}

        # 1. 从策略配置中获取字段
        for field in strategy.event_evidence_field_configs or []:
            field_dict[field["field_name"]] = EventInfoField(
                field_name=field["field_name"],
                display_name=field.get("display_name", field["field_name"]),
                example="",
                description=field.get("description", ""),
                is_show=field.get("is_show", True),
                duplicate_field=field.get("duplicate_field", False),
            )

        # 2. 从风险数据中获取字段
        if risk:
            try:
                event_evidence = json.loads(risk.event_evidence)[0] if risk.event_evidence else {}
            except (json.JSONDecodeError, IndexError, KeyError):
                event_evidence = {}

            for key, value in event_evidence.items():
                if key not in field_dict:
                    field_dict[key] = EventInfoField(
                        field_name=key,
                        display_name=key,
                        example="",
                        description="",
                        is_show=True,
                        duplicate_field=False,
                    )
                if has_permission:
                    field_dict[key]["example"] = preprocess_data(value)

        return list(field_dict.values())

    def perform_request(self, validated_request_data):
        """
        获取策略配置字段
        1. 没有策略：返回基础字段
        2. 有策略：组合策略配置和实际风险数据
        """
        strategy_id = validated_request_data.get("strategy_id")
        strategy: Optional[Strategy] = Strategy.objects.filter(strategy_id=strategy_id).first()
        if not strategy:
            return {
                "event_basic_field_configs": self.get_event_basic_field_configs(None, False),
                "event_data_field_configs": [],
                "event_evidence_field_configs": [],
                "risk_meta_field_config": self.get_risk_meta_field_config(None, None, False),
            }

        # 有策略，查找相关风险
        risk: Optional[Risk] = Risk.objects.filter(strategy_id=strategy_id).order_by("-event_time").first()
        has_permission = False

        if risk:
            # 权限认证
            permission = RiskViewPermission(actions=[ActionEnum.LIST_RISK], resource_meta=ResourceEnum.RISK)
            try:
                has_permission = permission.has_risk_permission(risk_id=risk.risk_id, operator=get_request_username())
            except PermissionException:
                pass

        return {
            "event_basic_field_configs": self.get_event_basic_field_configs(risk, has_permission),
            "event_data_field_configs": self.get_event_data_field_configs(strategy, risk, has_permission),
            "event_evidence_field_configs": self.get_event_evidence_field_configs(strategy, risk, has_permission),
            "risk_meta_field_config": self.get_risk_meta_field_config(strategy, risk, has_permission),
        }


class GetStrategyDisplayInfo(StrategyV2Base):
    """
    获取策略展示信息
    """

    name = gettext_lazy("获取策略展示信息")
    RequestSerializer = GetStrategyDisplayInfoRequestSerializer

    def perform_request(self, validated_request_data):
        strategy_ids = validated_request_data["strategy_ids"]
        strategies: QuerySet[Strategy] = Strategy.objects.filter(strategy_id__in=strategy_ids).only("risk_level")
        return {strategy.strategy_id: {"risk_level": strategy.risk_level} for strategy in strategies}


class LinkTableBase(AuditMixinResource, abc.ABC):
    tags = ["LinkTable"]
    audit_resource_type = ResourceEnum.LINK_TABLE

    def add_audit_instance_to_context(self, link_table: LinkTable, old_link_table: Optional[dict] = None):
        if old_link_table:
            setattr(link_table, "instance_origin_data", old_link_table)
        super().add_audit_instance_to_context(instance=LinkTableAuditInstance(link_table))

    def _save_tags(self, link_table_uid: str, tag_names: list) -> None:
        tags = resource.meta.save_tags([{"tag_name": t} for t in tag_names]) if tag_names else []
        desired_tag_ids = {t["tag_id"] for t in tags}
        relation_qs = LinkTableTag.objects.filter(link_table_uid=link_table_uid)
        existing_tag_ids = set(relation_qs.values_list("tag_id", flat=True))
        relation_qs.exclude(tag_id__in=desired_tag_ids).delete()
        create_missing_tag_bindings_in_order(
            relation_model=LinkTableTag,
            relation_resource_field="link_table_uid",
            resource_uid=link_table_uid,
            tag_names=tag_names,
            tags=tags,
            existing_tag_ids=existing_tag_ids,
        )


class CreateLinkTable(LinkTableBase):
    name = gettext_lazy("创建联表")
    RequestSerializer = CreateLinkTableRequestSerializer
    ResponseSerializer = CreateLinkTableResponseSerializer
    audit_action = ActionEnum.CREATE_LINK_TABLE

    @transaction.atomic()
    def create_link_table(self, validated_request_data) -> LinkTable:
        # pop tag
        tag_names = validated_request_data.pop("tags", [])
        # save link table
        link_table: LinkTable = LinkTable.objects.create(**validated_request_data, version=1)
        # save tag
        self._save_tags(link_table_uid=link_table.uid, tag_names=tag_names)
        return link_table

    @transaction.atomic
    def _create_local(self, validated_request_data):
        scene_id = validated_request_data.pop("scene_id", None)
        link_table = self.create_link_table(validated_request_data)
        # 创建 ResourceBinding 关联（scene_id 必传，序列化器已校验）
        BindingMetadataHelper.create_resource_binding(
            resource_id=str(link_table.uid),
            resource_type=ResourceVisibilityType.LINK_TABLE,
            scene_id=scene_id,
        )
        return link_table

    def _grant_creator(self, link_table):
        username = get_request_username()
        if username:
            resource_instance = ResourceEnum.LINK_TABLE.create_instance(link_table.uid)
            PermissionService(username=username).grant_creator_action(resource_instance)

    def _compensate_create_failure(self, link_table):
        with transaction.atomic():
            BindingMetadataHelper.delete_resource_binding(
                resource_id=link_table.uid,
                resource_type=ResourceVisibilityType.LINK_TABLE,
            )
            LinkTableTag.objects.filter(link_table_uid=link_table.uid).delete()
            LinkTable.objects.filter(uid=link_table.uid).delete()

    def perform_request(self, validated_request_data):
        link_table = self._create_local(validated_request_data)
        try:
            self._grant_creator(link_table)
        except Exception:
            try:
                self._compensate_create_failure(link_table)
            except Exception as error:  # best-effort compensation should not mask the original auth error
                logger.exception("[CreateLinkTable] compensate create failure failed: %s", error)
            raise
        # audit
        self.add_audit_instance_to_context(link_table)
        return link_table


class UpdateLinkTable(LinkTableBase):
    name = gettext_lazy("更新联表")
    RequestSerializer = UpdateLinkTableRequestSerializer
    ResponseSerializer = UpdateLinkTableResponseSerializer
    audit_action = ActionEnum.EDIT_LINK_TABLE

    @transaction.atomic()
    def update_link_table(self, validated_request_data) -> LinkTable:
        """
        更新联表
        如果更新联表的配置信息，则需要创建新版本的联表
        """
        uid = validated_request_data["uid"]
        tags = validated_request_data.pop("tags", Empty())
        # 获取最新版本的联表
        link_table = LinkTable.last_version_link_table(uid=uid)
        if not link_table:
            raise Http404(gettext("LinkTable not found: %s") % uid)
        # old link_table
        old_link_table = LinkTableInfoSerializer(link_table).data
        # 更新或创建新版本联表
        need_update_config = "config" in validated_request_data.keys()
        if not need_update_config:
            for key, value in validated_request_data.items():
                setattr(link_table, key, value)
            link_table.save(update_fields=validated_request_data.keys())
        else:
            create_link_table_params = {
                "namespace": link_table.namespace,
                "uid": link_table.uid,
                "version": link_table.version + 1,
                "name": link_table.name,
                "config": link_table.config,
                "description": link_table.description,
                "created_at": link_table.created_at,
                "created_by": link_table.created_by,
                **validated_request_data,
            }
            link_table = LinkTable.objects.create(**create_link_table_params)
        # save tag
        if not isinstance(tags, Empty):
            self._save_tags(link_table_uid=link_table.uid, tag_names=tags)
        # audit
        self.add_audit_instance_to_context(link_table, old_link_table)
        return link_table

    def perform_request(self, validated_request_data):
        return self.update_link_table(validated_request_data=validated_request_data)


class DeleteLinkTable(LinkTableBase):
    name = gettext_lazy("删除联表")
    audit_action = ActionEnum.DELETE_LINK_TABL

    @transaction.atomic()
    def perform_request(self, validated_request_data):
        uid = validated_request_data["uid"]
        # 如果有策略使用了该联表则不能删除
        if Strategy.objects.filter(strategy_type=StrategyType.RULE, link_table_uid=uid).exists():
            raise LinkTableHasStrategy()
        link_table = LinkTable.last_version_link_table(uid=uid)
        if not link_table:
            raise Http404(gettext("LinkTable not found: %s") % uid)
        # audit
        self.add_audit_instance_to_context(link_table)
        # 删除联表
        LinkTableTag.objects.filter(link_table_uid=uid).delete()
        LinkTable.objects.filter(uid=uid).delete()
        BindingMetadataHelper.delete_resource_binding(
            resource_id=uid,
            resource_type=ResourceVisibilityType.LINK_TABLE,
        )


class ListLinkTable(LinkTableBase):
    name = gettext_lazy("查询联表列表")
    RequestSerializer = ListLinkTableRequestSerializer
    audit_action = ActionEnum.LIST_LINK_TABLE
    bind_request = True

    def perform_request(self, validated_request_data):
        request = validated_request_data.pop("_request")
        tags = validated_request_data.pop("tags", [])
        sort = validated_request_data.pop("sort", [])
        no_tag = validated_request_data.pop("no_tag", False)
        # 场景过滤
        scene_id = validated_request_data.pop("scene_id", None)
        # 获取最新版本的联表
        link_tables = LinkTable.list_max_version_link_table().filter(**validated_request_data)
        # 按场景过滤（通过 ResourceBinding）
        link_tables = SceneScopeFilter.filter_queryset(
            queryset=link_tables,
            scene_id=scene_id,
            resource_type=ResourceVisibilityType.LINK_TABLE,
            pk_field="uid",
        )
        # 过滤标签
        if no_tag or int(NO_TAG_ID) in tags:
            link_table_uids = LinkTableTag.objects.values_list("link_table_uid").distinct()
            link_tables = link_tables.exclude(uid__in=link_table_uids)
        elif tags:
            link_table_uids = LinkTableTag.objects.filter(tag_id__in=tags).values_list("link_table_uid")
            link_tables = link_tables.filter(uid__in=link_table_uids)
        # 排序
        if sort:
            link_tables = link_tables.order_by(*sort)
        # 分页
        link_tables, page = paginate_queryset(queryset=link_tables, request=request)
        if sort:
            link_tables = link_tables.order_by(*sort)
        link_table_uids = link_tables.values("uid")
        # 填充标签
        all_tags = LinkTableTag.objects.filter(link_table_uid__in=link_table_uids)
        tag_map = defaultdict(list)
        for t in all_tags:
            tag_map[t.link_table_uid].append(t.tag_id)
        # 填充关联的策略数
        strategies = Strategy.objects.filter(strategy_type=StrategyType.RULE, link_table_uid__in=link_table_uids)
        strategy_cnt_map = {
            strategy["link_table_uid"]: strategy["count"]
            for strategy in strategies.values("link_table_uid").annotate(count=Count("link_table_uid")).order_by()
        }
        # 填充关联的最小联表版本
        strategy_version_map = {
            strategy["link_table_uid"]: strategy["version"]
            for strategy in strategies.values("link_table_uid").annotate(version=Min("link_table_version")).order_by()
        }
        for link_table in link_tables:
            # 填充关联的策略数
            setattr(link_table, "strategy_count", strategy_cnt_map.get(link_table.uid, 0))
            # 填充标签
            setattr(link_table, "tags", tag_map.get(link_table.uid, []))
            # 填充是否存在需要更新的策略
            setattr(
                link_table,
                "need_update_strategy",
                strategy_version_map.get(link_table.uid, link_table.version) < link_table.version,
            )
        # 响应
        return page.get_paginated_response(data=ListLinkTableResponseSerializer(instance=link_tables, many=True).data)


class ListLinkTableAll(LinkTableBase):
    name = gettext_lazy("查询所有联表")
    RequestSerializer = ListLinkTableAllRequestSerializer
    ResponseSerializer = ListLinkTableAllResponseSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        link_tables = LinkTable.list_max_version_link_table()
        # 不传 scene_id：平台视角（全局策略选择器）返回全部联表；传了按场景过滤
        scene_id = validated_request_data.get("scene_id")
        if not scene_id:
            return link_tables
        return SceneScopeFilter.filter_queryset(
            queryset=link_tables,
            scene_id=scene_id,
            resource_type=ResourceVisibilityType.LINK_TABLE,
            pk_field="uid",
        )


class GetLinkTable(LinkTableBase):
    name = gettext_lazy("查询联表详情")
    RequestSerializer = GetLinkTableRequestSerializer
    ResponseSerializer = GetLinkTableResponseSerializer
    audit_action = ActionEnum.VIEW_LINK_TABLE

    def perform_request(self, validated_request_data):
        uid = validated_request_data["uid"]
        version = validated_request_data.get("version")
        if version:
            link_table = get_object_or_404(LinkTable, uid=uid, version=version)
        else:
            link_table = LinkTable.last_version_link_table(uid)
        if not link_table:
            raise Http404(gettext("LinkTable not found: %s") % uid)
        # 填充标签
        setattr(link_table, "tags", LinkTableTag.objects.filter(link_table_uid=uid).values_list("tag_id", flat=True))
        return link_table


class ListLinkTableTags(LinkTableBase):
    name = gettext_lazy("查询联表标签列表")
    RequestSerializer = ListLinkTableTagsRequestSerializer
    ResponseSerializer = ListLinkTableTagsResponseSerializer
    many_response_data = True
    audit_action = ActionEnum.LIST_LINK_TABLE

    def perform_request(self, validated_request_data):
        scene_id = validated_request_data["scene_id"]
        link_tables = SceneScopeFilter.filter_queryset(
            queryset=LinkTable.list_max_version_link_table(),
            scene_id=scene_id,
            resource_type=ResourceVisibilityType.LINK_TABLE,
            pk_field="uid",
        )
        link_table_uids = list(link_tables.values_list("uid", flat=True))
        # load all tags
        # 以绑定记录 id（最近一次绑定）排序，最后添加的标签排最后
        tag_count = list(
            LinkTableTag.objects.filter(link_table_uid__in=link_table_uids)
            .values("tag_id")
            .annotate(link_table_count=Count("tag_id"), last_binding_id=Max("id"))
            .order_by("last_binding_id")
        )
        tag_map = {t.tag_id: {"name": t.tag_name} for t in Tag.objects.all()}
        for t in tag_count:
            t.pop("last_binding_id", None)
            t.update({"tag_name": tag_map.get(t["tag_id"], {}).get("name", t["tag_id"])})
        # add no tags
        tagged_link_table_uids = set(
            LinkTableTag.objects.filter(link_table_uid__in=link_table_uids)
            .values_list("link_table_uid", flat=True)
            .distinct()
        )
        no_tag_count = len(set(link_table_uids) - tagged_link_table_uids)
        tag_count = [
            {
                "tag_name": str(NO_TAG_NAME),
                "tag_id": NO_TAG_ID,
                "link_table_count": no_tag_count,
            }
        ] + tag_count
        # response
        return tag_count


class RuleAuditSourceTypeCheck(StrategyV2Base):
    name = gettext_lazy("规则审计调度类型检查")
    RequestSerializer = RuleAuditSourceTypeCheckReqSerializer
    ResponseSerializer = RuleAuditSourceTypeCheckRespSerializer

    def perform_request(self, validated_request_data):
        namespace = validated_request_data["namespace"]
        config_type = validated_request_data["config_type"]
        rt_id = validated_request_data.get("rt_id")
        link_table_dict = validated_request_data.get("link_table")
        checker = RuleAuditSourceTypeChecker(namespace=namespace)
        if config_type == RuleAuditConfigType.LINK_TABLE.value:
            link_table: LinkTable = get_object_or_404(LinkTable, **link_table_dict)
            support_source_types = checker.link_table_support_source_types(link_table)
        else:
            support_source_types = checker.rt_support_source_types(rt_id)
        return {"support_source_types": support_source_types}


class StrategyRunningStatusList(StrategyV2Base):
    name = gettext_lazy("查询策略运行状态列表")
    RequestSerializer = StrategyRunningStatusListReqSerializer
    ResponseSerializer = StrategyRunningStatusListRespSerializer

    def perform_request(self, validated_request_data):
        strategy_id: int = validated_request_data["strategy_id"]
        start_time: datetime.datetime = validated_request_data["start_time"]
        end_time: datetime.datetime = validated_request_data["end_time"]
        limit = validated_request_data["limit"]
        offset = validated_request_data["offset"]
        strategy = get_object_or_404(Strategy, strategy_id=strategy_id)
        h = StrategyRunningStatusHandler.get_typed_handler(
            strategy=strategy,
            start_time=start_time,
            end_time=end_time,
            limit=limit,
            offset=offset,
        )
        if not h:
            return {"strategy_running_status": []}
        strategy_running_status = h.get_strategy_running_status()
        return {"strategy_running_status": strategy_running_status}


# ============== 报告相关接口 ==============


class ReportBase(AuditMixinResource, abc.ABC):
    """报告相关接口基类"""

    tags = ["Report"]


class ListRiskVariables(ReportBase):
    """
    获取报告风险变量列表

    返回可用于报告模板的风险字段列表，前端使用时需加 `risk.` 前缀。
    """

    name = gettext_lazy("获取报告风险变量列表")
    ResponseSerializer = RiskVariableResponseSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        from services.web.risk.report.serializers import ReportRiskVariableSerializer

        return ReportRiskVariableSerializer.get_field_definitions()


class ListAggregationFunctions(ReportBase):
    """
    获取聚合函数列表

    返回可用的聚合函数列表，包含每个函数适用的 BKBase 字段类型。
    """

    name = gettext_lazy("获取聚合函数列表")
    ResponseSerializer = AggregationFunctionResponseSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        from services.web.risk.constants import AggregationFunction

        return [
            {
                "id": func.value,
                "name": str(func.label),
                "supported_field_types": AggregationFunction.get_supported_field_types(func.value),
            }
            for func in AggregationFunction
        ]


class RetrieveStrategy(StrategyV2Base):
    """
    获取策略详情

    返回策略全量配置（包含 report_config），用于策略编辑页面。
    复用 LIST_STRATEGY 权限。
    """

    name = gettext_lazy("获取策略详情")
    audit_action = ActionEnum.LIST_STRATEGY
    RequestSerializer = RetrieveStrategyRequestSerializer
    ResponseSerializer = StrategyDetailSerializer

    def perform_request(self, validated_request_data):
        strategy_id = validated_request_data["strategy_id"]
        strategy = get_object_or_404(Strategy, strategy_id=strategy_id)
        # 回填绑定与可见范围
        self.attach_binding_visibility([strategy])
        return strategy


class PreviewRiskReport(StrategyV2Base):
    """
    报告预览（异步）

    根据传入的 report_config，使用指定风险单数据进行渲染预览。
    用于策略配置页面预览模板效果。
    权限：ViewSet 校验样本风险可见，且可编辑源策略或在其归属范围创建策略。
    """

    name = gettext_lazy("报告预览")
    RequestSerializer = PreviewReportRequestSerializer
    ResponseSerializer = PreviewReportResponseSerializer

    def perform_request(self, validated_request_data):
        risk_id = validated_request_data["risk_id"]
        report_config_data = validated_request_data["report_config"]

        # 获取风险
        risk = get_object_or_404(Risk, risk_id=risk_id)

        # 解析报告配置（预览使用前端传入的配置）
        report_config = ReportConfig.model_validate(report_config_data)

        # 提交渲染任务（预览报告，启用缓存）
        async_result = submit_render_task(risk=risk, report_config=report_config, enable_cache=True)

        return {"task_id": async_result.id, "status": "PENDING"}
