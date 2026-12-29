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
import json
from contextvars import ContextVar
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

from blueapps.utils.logger import logger
from blueapps.utils.request_provider import get_request_username
from django.conf import settings
from django.utils.translation import gettext, gettext_lazy
from pydantic import ValidationError as PydanticValidationError
from rest_framework import serializers

from api.bk_base.constants import UserAuthActionEnum
from apps.exceptions import MetaConfigNotExistException
from apps.meta.constants import OrderTypeChoices
from apps.meta.serializers import (
    BatchUpdateEnumMappingSerializer,
    EnumMappingByCollectionKeysSerializer,
    EnumMappingByCollectionSerializer,
)
from apps.meta.utils.builtin_assets import get_builtin_asset_system_id
from apps.notice.models import NoticeGroup
from apps.notice.utils import is_email_only_group
from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.resource_types import ResourceEnum
from core.serializers import ChoiceListSerializer, OrderSerializer
from core.sql.model import HavingCondition, WhereCondition
from services.web.analyze.constants import (
    ControlTypeChoices,
    FilterConnector,
    FilterOperator,
    FlowDataSourceNodeType,
    OffsetUnit,
)
from services.web.analyze.exceptions import ControlNotExist
from services.web.analyze.models import Control, ControlVersion
from services.web.bkbase import metadata as bkbase_metadata
from services.web.bkbase import permissions as bkbase_permissions
from services.web.bkbase.common import get_bkbase_version
from services.web.bkbase.constants import BKBaseVersion
from services.web.common.caller_permission import CALLER_RESOURCE_TYPE_CHOICES
from services.web.common.constants import ScopeType
from services.web.common.scope_permission import ScopeContext, ScopePermission
from services.web.databus.constants import JoinDataType, SnapshotRunningStatus
from services.web.databus.models import CollectorPlugin, Snapshot
from services.web.risk.bksec.config import BkSecConfig
from services.web.risk.bksec.constants import (
    BKSEC_FIELD_INITIAL_OWNER,
    BKSEC_FIELD_RISK_ASSET,
    BKSEC_FIELD_TARGET_TYPE,
)
from services.web.risk.constants import EVENT_BASIC_MAP_FIELDS, EventMappingFields
from services.web.risk.report_config import ReportConfig
from services.web.scene.constants import (
    BindingType,
    ResourceVisibilityType,
    VisibilityScope,
)
from services.web.scene.data_filter import SceneDataFilter
from services.web.scene.filters import CompositeScopeFilter
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.strategy_v2.constants import (
    BKMONITOR_AGG_INTERVAL_MIN,
    STRATEGY_SCHEDULE_TIME,
    STRATEGY_STATUS_DEFAULT_INTERVAL,
    ConnectorChoices,
    DispatchMode,
    LinkTableJoinType,
    LinkTableTableType,
    ListLinkTableSortField,
    ListTableType,
    RiskLevel,
    RuleAuditAggregateType,
    RuleAuditConditionOperator,
    RuleAuditConfigType,
    RuleAuditFieldType,
    RuleAuditSourceType,
    RuleAuditWhereConnector,
    StrategyAlgorithmOperator,
    StrategyOperator,
    StrategyReportStatus,
    StrategySource,
    StrategyType,
    TableType,
)
from services.web.strategy_v2.exceptions import (
    LinkTableNameExist,
    SchedulePeriodInvalid,
    StrategyTypeNotSupport,
)
from services.web.strategy_v2.models import (
    DispatchRule,
    LinkTable,
    Strategy,
    StrategyRule,
    StrategyTool,
)
from services.web.tool.constants import DrillConfig, TargetValueTypeEnum
from services.web.tool.models import Tool

# 仅由 CreateStrategy.request_for_init 在进程内设置，外部公开请求无法伪造。
INIT_STRATEGY_REQUEST = ContextVar("init_strategy_request", default=None)

# 从 Pydantic BaseModel 生成的 DRF 序列化器类
ReportConfigSerializer = type(ReportConfig.drf_serializer())


class BkSecFieldMappingSerializer(serializers.Serializer):
    """BKSEC 工单字段映射项（空串合法：可选字段不填值；必填语义由 validate_for_submit 把关）"""

    key = serializers.CharField(required=False, allow_blank=True, default="")
    name = serializers.CharField(required=False, allow_blank=True, default="")
    value = serializers.CharField(required=False, allow_blank=True, default="")
    required = serializers.BooleanField(required=False, default=False)


class BkSecConfigSerializer(serializers.Serializer):
    """BKSEC 安全工单配置（空串合法；启用时的必填约束由 validate_for_submit 把关）"""

    enabled = serializers.BooleanField(required=False, default=False)
    project_id = serializers.CharField(required=False, allow_blank=True, default="")
    risk_type_id = serializers.CharField(required=False, allow_blank=True, default="")
    risk_type_name = serializers.CharField(required=False, allow_blank=True, default="")
    target = serializers.CharField(required=False, allow_blank=True, default="")
    target_type = serializers.CharField(required=False, allow_blank=True, default="")
    operator = serializers.CharField(required=False, allow_blank=True, default="")
    source_type = serializers.CharField(required=False, allow_blank=True, default="bk-audit")
    field_mappings = BkSecFieldMappingSerializer(many=True, required=False, default=list)


def merge_select_field_type(strategy: Strategy, event_data_field_configs: List[dict]) -> List[dict]:
    """
    将策略 configs.select 中的 field_type 合并到 event_data_field_configs，按 (field_name, display_name) 唯一键匹配。
    """

    if not strategy or not event_data_field_configs:
        return event_data_field_configs

    select_fields = (strategy.configs or {}).get("select", []) if isinstance(strategy.configs, dict) else []

    field_type_map = {
        select["display_name"]: select["field_type"] for select in select_fields if select.get("field_type")
    }

    for field in event_data_field_configs:
        field_name = field["field_name"]
        field_type = field_type_map.get(field_name)
        if field_type:
            field["field_type"] = field_type
        else:
            field["field_type"] = None
    return event_data_field_configs


class MapFieldSerializer(serializers.Serializer):
    source_field = serializers.CharField(
        label=gettext_lazy("Source Field"),
        required=False,
        help_text=gettext_lazy("来源字段的display_name，在查询中唯一"),
    )
    target_value = serializers.CharField(
        label=gettext_lazy("Target Value"), required=False, help_text=gettext_lazy("固定值")
    )

    def validate(self, attrs):
        # 来源字段和目标值至少设置一个,优先级：目标值>来源字段
        attrs = super().validate(attrs)
        if not any([attrs.get("source_field"), attrs.get("target_value")]):
            raise serializers.ValidationError(gettext("Source Field or Target Value must be set at least one"))
        return attrs


class EnumMappingConfigSerializer(BatchUpdateEnumMappingSerializer):
    related_type = serializers.CharField(max_length=255, read_only=True, default="strategy")
    related_object_id = serializers.CharField(max_length=255, read_only=True, default="strategy_id")
    # Ensure collection_id is not user-modifiable and auto-generated key
    collection_id = serializers.CharField(read_only=True, default='auto-generate')


class EnumMappingByCollectionWithCallerSerializer(EnumMappingByCollectionSerializer):
    """
    枚举集合查询（携带可选的 caller 权限上下文）
    """

    # 可选：调用方上下文（目前支持 risk）
    caller_resource_type = serializers.ChoiceField(required=False, choices=CALLER_RESOURCE_TYPE_CHOICES)
    caller_resource_id = serializers.CharField(required=False, allow_blank=True)


class EnumMappingByCollectionKeysWithCallerSerializer(EnumMappingByCollectionKeysSerializer):
    """
    枚举查询（携带可选的 caller 权限上下文）
    """

    # 可选：调用方上下文（目前支持 risk）
    caller_resource_type = serializers.ChoiceField(required=False, choices=CALLER_RESOURCE_TYPE_CHOICES)
    caller_resource_id = serializers.CharField(required=False, allow_blank=True)


class EventFieldSerializer(serializers.Serializer):
    field_name = serializers.CharField(label=gettext_lazy("Field Name"))
    display_name = serializers.CharField(label=gettext_lazy("Field Display Name"))
    is_priority = serializers.BooleanField(label=gettext_lazy("Is Priority"))
    description = serializers.CharField(label=gettext_lazy("Field Description"), default="", allow_blank=True)
    enum_mappings = EnumMappingConfigSerializer(
        label=gettext_lazy("Enum Mappings"),
        required=False,
        allow_null=True,
    )
    drill_config = DrillConfig.drf_serializer(label=gettext_lazy("下钻配置"), many=True, default=list, allow_null=True)
    is_show = serializers.BooleanField(label=gettext_lazy("是否展示"), default=True)
    duplicate_field = serializers.BooleanField(label=gettext_lazy("是否去重字段"), default=False, required=False)
    field_type = serializers.CharField(
        label=gettext_lazy("Field Type"), required=False, default=None, allow_null=True, allow_blank=True
    )


class EventBasicFieldSerializer(EventFieldSerializer):
    map_config = MapFieldSerializer(label=gettext_lazy("Map Field"), required=False, allow_null=True)


def _check_v4_personal_table_permission(rt_ids, *, error_field):
    """保存时只批查需要个人授权的结果表，沿用调用方的校验错误字段。"""
    ids = list(dict.fromkeys(rt_id for rt_id in rt_ids if rt_id))
    if not ids:
        return
    try:
        rows = bkbase_permissions.check_current_user_result_tables(ids)
    except Exception as error:
        logger.warning("BKBase personal RT permission check failed: %s", type(error).__name__)
        raise serializers.ValidationError({error_field: gettext("校验用户权限失败，无法验证数据表[%s]的权限") % ",".join(ids)}) from error
    allowed = {row["object_id"] for row in rows if row["result"] is True}
    denied = [rt_id for rt_id in ids if rt_id not in allowed]
    if denied:
        raise serializers.ValidationError({error_field: gettext("当前用户没有权限使用数据表[%s]") % ",".join(denied)})


class StrategySerializer(serializers.Serializer):
    strategy_type = serializers.ChoiceField(
        label=gettext_lazy("Storage Type"), choices=StrategyType.choices, default=StrategyType.MODEL.value
    )

    @staticmethod
    def _get_strategy_scene_id(strategy_id: int) -> int | None:
        if not strategy_id:
            return None
        return (
            ResourceBindingScene.objects.filter(
                scene__is_deleted=False,
                binding__resource_type=ResourceVisibilityType.STRATEGY,
                binding__resource_id=str(strategy_id),
            )
            .values_list("scene_id", flat=True)
            .first()
        )

    def get_scene_id(self, validated_request_data: dict) -> int | None:
        return validated_request_data.get("scene_id") or self._get_strategy_scene_id(
            validated_request_data.get("strategy_id")
        )

    @staticmethod
    def _raise_missing_resource_error(field_name: str, resource_label: str, resource_ids: List[str]) -> None:
        raise serializers.ValidationError(
            {field_name: gettext("%s不存在: %s") % (resource_label, ",".join(sorted(resource_ids)))}
        )

    @staticmethod
    def _raise_scene_mismatch_error(
        field_name: str, resource_label: str, resource_ids: List[str], scene_id: int
    ) -> None:
        raise serializers.ValidationError(
            {field_name: gettext("%s[%s]不属于场景[%s]") % (resource_label, ",".join(sorted(resource_ids)), scene_id)}
        )

    def _validate_notice_groups(
        self, field_name: str, group_ids: List[int], scene_id: int | None, allow_email_only: bool = False
    ) -> None:
        if scene_id is None or not group_ids:
            return

        expected_ids = {str(group_id) for group_id in group_ids}
        groups = {str(group.group_id): group for group in NoticeGroup.objects.filter(group_id__in=group_ids)}
        existing_ids = set(groups)
        missing_ids = expected_ids - existing_ids
        if missing_ids:
            self._raise_missing_resource_error(field_name, gettext("通知组"), list(missing_ids))

        # 处理人/关注人/确认人等人员字段不能引用仅含邮箱的通知组（邮箱仅用于通知）；
        # 升级组（allow_email_only=True）属纯通知用途，允许纯邮箱组。
        if not allow_email_only:
            email_only_ids = [group_id for group_id, group in groups.items() if is_email_only_group(group.group_member)]
            if email_only_ids:
                raise serializers.ValidationError(
                    {field_name: gettext("通知组[%s]仅含邮箱成员，不能作为处理人/关注人/确认人引用") % ",".join(sorted(email_only_ids))}
                )

        bound_ids = {
            resource_id
            for resource_id in ResourceBindingScene.objects.filter(
                scene_id=scene_id,
                scene__is_deleted=False,
                binding__resource_type=ResourceVisibilityType.NOTICE_GROUP,
                binding__resource_id__in=expected_ids,
            ).values_list("binding__resource_id", flat=True)
        }
        invalid_ids = expected_ids - bound_ids
        if invalid_ids:
            self._raise_scene_mismatch_error(field_name, gettext("通知组"), list(invalid_ids), scene_id)

    def _validate_escalation_user_group(self, field_name: str, config: dict, scene_id: int | None) -> None:
        """校验时限配置中的升级用户组：存在 + 场景归属（允许纯邮箱组，升级为纯通知用途）。

        仅当启用时限且启用升级时校验；升级组 ID 需为正整数（由 _check_positive_int 保证结构，
        此处对非法值直接缺失提示，避免按字符串误查）。
        """
        if scene_id is None or not config:
            return
        if not config.get("enabled"):
            return
        escalation = config.get("escalation") or {}
        if not escalation.get("enabled"):
            return
        group_id = escalation.get("user_group_id")
        if group_id is None:
            return
        try:
            group_id = int(group_id)
        except (TypeError, ValueError):
            raise serializers.ValidationError({field_name: gettext("升级用户组ID必须为正整数")})
        if group_id <= 0:
            raise serializers.ValidationError({field_name: gettext("升级用户组ID必须为正整数")})
        self._validate_notice_groups(field_name, [group_id], scene_id, allow_email_only=True)

    @staticmethod
    def _iter_drill_tools(validated_request_data: dict):
        for field_configs in (
            validated_request_data["event_basic_field_configs"],
            validated_request_data["event_data_field_configs"],
            validated_request_data["event_evidence_field_configs"],
            validated_request_data["risk_meta_field_config"],
        ):
            for field_config in field_configs:
                for drill in field_config.get("drill_config") or []:
                    tool = drill.get("tool") or {}
                    if tool.get("uid") and tool.get("version") is not None:
                        yield str(tool["uid"]), int(tool["version"])

    def _validate_drill_tools(self, validated_request_data: dict, scene_id: int | None) -> None:
        if scene_id is None:
            return

        requested_pairs = set(self._iter_drill_tools(validated_request_data))
        if not requested_pairs:
            return

        expected_uids = {uid for uid, _ in requested_pairs}
        existing_pairs = {
            (str(uid), int(version))
            for uid, version in Tool.objects.filter(uid__in=expected_uids).values_list("uid", "version")
        }
        missing_pairs = requested_pairs - existing_pairs
        if missing_pairs:
            missing_ids = [f"{uid}:{version}" for uid, version in sorted(missing_pairs)]
            self._raise_missing_resource_error("tool", gettext("工具"), missing_ids)

        visible_uids = {
            str(uid)
            for uid in CompositeScopeFilter.filter_queryset(
                queryset=Tool.all_latest_tools().filter(uid__in=expected_uids),
                scene_id=scene_id,
                resource_type=ResourceVisibilityType.TOOL,
                pk_field="uid",
            ).values_list("uid", flat=True)
        }
        invalid_uids = expected_uids - visible_uids
        if invalid_uids:
            self._raise_scene_mismatch_error("tool", gettext("工具"), list(invalid_uids), scene_id)

        # 默认值校验：与工具执行时 _validate_default_value_permissions 逻辑一致
        self._validate_drill_tool_default_values(validated_request_data, scene_id)

    def _get_user_allowed_scopes(self, username: str) -> Tuple[List[str], List[str]]:
        """
        获取当前用户有权限的场景和系统 ID 列表
        """

        scope_permission = ScopePermission(username=username)
        scene_ids = scope_permission.get_scene_ids(ScopeContext(ScopeType.CROSS_SCENE), ActionEnum.VIEW_SCENE)
        system_ids = scope_permission.get_system_ids(ScopeContext(ScopeType.CROSS_SYSTEM), ActionEnum.VIEW_SYSTEM)
        return [str(scene_id) for scene_id in scene_ids], list(system_ids)

    def _validate_drill_tool_default_values(self, validated_request_data: dict, scene_id: int | None) -> None:
        """
        校验下钻配置中工具默认值校验
        """
        from services.web.common.default_value_validator import DefaultValueValidator

        if scene_id is None:
            return

        expected_uids = {uid for uid, _ in self._iter_drill_tools(validated_request_data)}
        if not expected_uids:
            return

        # 当前用户有权限的场景/系统列表
        username = get_request_username()
        if not username:
            return
        user_allowed_scene_ids, user_allowed_system_ids = self._get_user_allowed_scopes(username)

        # 批量获取下钻工具的最新版本配置
        tools = {str(tool.uid): tool for tool in Tool.all_latest_tools().filter(uid__in=expected_uids)}

        validator = DefaultValueValidator()

        for field_configs in (
            validated_request_data.get("event_basic_field_configs", []),
            validated_request_data.get("event_data_field_configs", []),
            validated_request_data.get("event_evidence_field_configs", []),
            validated_request_data.get("risk_meta_field_config", []),
        ):
            for field_config in field_configs:
                for drill in field_config.get("drill_config") or []:
                    tool = drill.get("tool") or {}
                    tool_uid = tool.get("uid")
                    if not tool_uid:
                        continue
                    tool_obj = tools.get(str(tool_uid))
                    if not tool_obj or not tool_obj.config:
                        continue

                    config = tool_obj.config
                    input_variables = config.get("input_variable") or []
                    var_config_map = {var.get("raw_name"): var for var in input_variables if var.get("raw_name")}

                    # 构建 tool_variables 格式：[{"raw_name": "...", "value": "..."}]

                    tool_variables = []
                    for item in drill.get("config") or []:
                        source_field = item.get("source_field")
                        if not source_field:
                            continue
                        var_config = var_config_map.get(source_field)
                        if var_config is None:
                            continue

                        # 只校验固定值（动态字段引用不需要校验）
                        if item.get("target_value_type") != TargetValueTypeEnum.FIXED_VALUE.value:
                            continue

                        tool_variables.append(
                            {
                                "raw_name": source_field,
                                "value": item.get("target_value"),
                            }
                        )

                    # 如果没有需要校验的变量，跳过
                    if not tool_variables:
                        continue

                    validator.validate_tool_default_values(
                        tool_config=config,
                        tool_variables=tool_variables,
                        resource_type=ResourceVisibilityType.TOOL,
                        resource_id=tool_uid,
                        user_allowed_scene_ids=set(user_allowed_scene_ids),
                        user_allowed_system_ids=set(user_allowed_system_ids),
                    )

    def _validate_link_table(self, validated_request_data: dict, scene_id: int | None) -> None:
        if scene_id is None or validated_request_data.get("strategy_type") != StrategyType.RULE.value:
            return
        if validated_request_data["configs"]["config_type"] != RuleAuditConfigType.LINK_TABLE.value:
            return

        link_table = validated_request_data["configs"]["data_source"]["link_table"]
        link_table_uid = str(link_table["uid"])
        link_table_version = link_table.get("version")
        if not link_table_uid or link_table_version is None:
            return

        if not LinkTable.objects.filter(uid=link_table_uid, version=link_table_version).exists():
            self._raise_missing_resource_error("link_table", gettext("联表"), [f"{link_table_uid}:{link_table_version}"])

        is_bound = ResourceBindingScene.objects.filter(
            scene_id=scene_id,
            scene__is_deleted=False,
            binding__resource_type=ResourceVisibilityType.LINK_TABLE,
            binding__resource_id=link_table_uid,
        ).exists()
        if not is_bound:
            self._raise_scene_mismatch_error("link_table", gettext("联表"), [link_table_uid], scene_id)

    def _validate_scene_resources(self, validated_request_data: dict) -> None:
        # 这里依赖 DRF 字段校验后的结构：新建策略直接取 scene_id，更新策略按 strategy_id 反查绑定场景。
        # 子资源只允许引用同场景资源，避免跨场景复用通知组、联表或下钻工具。
        if validated_request_data.get("binding_type") == BindingType.PLATFORM_BINDING:
            return
        scene_id = self.get_scene_id(validated_request_data)
        self._validate_notice_groups("notice_groups", validated_request_data.get("notice_groups", []), scene_id)
        self._validate_notice_groups("processor_groups", validated_request_data["processor_groups"], scene_id)
        self._validate_drill_tools(validated_request_data, scene_id)
        self._validate_link_table(validated_request_data, scene_id)

    def _validate_strategy_type(self, validated_request_data: dict):
        """
        校验策略类型
        """

        strategy_type = validated_request_data["strategy_type"]
        sql_value = validated_request_data.get("sql")
        if sql_value and strategy_type != StrategyType.RULE.value:
            raise serializers.ValidationError(gettext("SQL is only allowed for rule strategy"))
        if strategy_type == StrategyType.MODEL.value:
            if not (validated_request_data.get("control_id") and validated_request_data.get("control_version")):
                raise serializers.ValidationError(
                    gettext("control_id and control_version are required when strategy_type is model"),
                )
            # check control
            if not ControlVersion.objects.filter(
                control_id=validated_request_data["control_id"],
                control_version=validated_request_data["control_version"],
            ).exists():
                raise serializers.ValidationError(gettext("Control Version not Exists"))
        elif strategy_type == StrategyType.RULE.value:
            if validated_request_data.get("configs", {}).get("config_type") != RuleAuditConfigType.LINK_TABLE:
                validated_request_data["link_table_uid"] = None
                validated_request_data["link_table_version"] = None
                return
            link_table = validated_request_data.get("configs", {}).get("data_source", {}).get("link_table", {})
            # 提取策略内的联表信息
            validated_request_data["link_table_uid"] = link_table.get("uid")
            validated_request_data["link_table_version"] = link_table.get("version")

    def _validate_configs(self, validated_request_data: dict):
        """
        校验策略配置
        """

        strategy_type = validated_request_data["strategy_type"]
        # 模型审计
        if strategy_type == StrategyType.MODEL.value:
            control_type_id = Control.objects.get(control_id=validated_request_data["control_id"]).control_type_id
            if control_type_id == ControlTypeChoices.BKM.value:
                configs_serializer_class = BKMStrategySerializer
            elif control_type_id == ControlTypeChoices.AIOPS.value:
                configs_serializer_class = AIOPSConfigSerializer
            else:
                raise ControlNotExist()
        # 规则审计
        elif strategy_type == StrategyType.RULE.value:
            configs_serializer_class = RuleAuditSerializer
        else:
            raise StrategyTypeNotSupport()
        configs_serializer = configs_serializer_class(data=validated_request_data["configs"])
        configs_serializer.is_valid(raise_exception=True)
        validated_request_data["configs"] = configs_serializer.validated_data
        return validated_request_data

    def _validate_event_basic_field_configs(self, validated_request_data: dict):
        """
        校验事件基本信息字段配置
        """
        strategy_type = validated_request_data["strategy_type"]
        if strategy_type != StrategyType.RULE.value:
            return
        event_basic_field_configs = validated_request_data["event_basic_field_configs"]
        mapped_fields = {field["field_name"] for field in event_basic_field_configs if field.get("map_config")}
        # 检查需要配置映射的字段
        for field in EVENT_BASIC_MAP_FIELDS:
            if field.field_name not in mapped_fields:
                raise serializers.ValidationError(gettext("%s Need to configure mapping") % field.description)
        # 保留字段（event_data/strategy_id/strategy_rule_id）的输出由 SQL 构造固定生成：
        # 普通策略 = UDF 拼装 event_data / 策略ID / 命中规则ID；系统策略 = 来源字段直传。
        # 映射配置会产生同名列或覆盖命中结果（错绑规则），与 rule_audit SQL 构造口径一致，此处直接拒绝
        reserved_fields = {
            EventMappingFields.EVENT_DATA.field_name,
            EventMappingFields.STRATEGY_ID.field_name,
            EventMappingFields.STRATEGY_RULE_ID.field_name,
        }
        is_system_strategy = validated_request_data.get("source") == StrategySource.SYSTEM.value
        map_config_by_name = {
            f["field_name"]: f["map_config"] for f in event_basic_field_configs if f.get("map_config")
        }
        for field_name in reserved_fields & mapped_fields:
            if is_system_strategy:
                # 系统策略：保留字段仅支持来源字段直传，固定值会覆盖直传结果
                if map_config_by_name[field_name].get("target_value"):
                    raise serializers.ValidationError(gettext("系统策略保留字段[%s]仅支持来源字段映射，不支持固定值") % field_name)
                continue
            raise serializers.ValidationError(gettext("字段[%s]为系统保留字段，不支持配置映射") % field_name)
        return validated_request_data

    def _validate_report_config(self, validated_request_data: dict):
        """
        校验报告配置

        规则：如果 report_enabled 开启，则必须有 report_config
        """
        report_enabled = validated_request_data.get("report_enabled", False)
        report_config = validated_request_data.get("report_config")

        if report_enabled and not report_config:
            raise serializers.ValidationError(gettext("report_config is required when report_enabled is True"))

    def _validate_bksec_config(self, validated_request_data: dict):
        """
        校验 BKSEC 安全工单配置（仅正式提交时调用，草稿允许不完整）

        规则：enabled 开启时必须选择风险类型，且必填字段（风险资产信息/初始责任人）已配置；
        平台/全局策略不支持 BKSEC 发单（需求范围仅场景策略）。
        """
        bksec_config = validated_request_data.get("bksec_config")
        if not bksec_config:
            return
        if validated_request_data.get("binding_type") == BindingType.PLATFORM_BINDING:
            raise serializers.ValidationError(gettext("BKSEC 安全工单仅支持场景策略，平台/全局策略不支持"))
        try:
            config = BkSecConfig.model_validate(bksec_config)
            config.validate_for_submit()
        except ValueError as err:
            raise serializers.ValidationError(gettext("BKSEC 安全工单配置不合法：%s") % err)
        except Exception as err:  # NOCC:broad-except(配置结构错误)
            raise serializers.ValidationError(gettext("BKSEC 安全工单配置结构不合法：%s") % err)

        # 回写归一化结果：target/target_type/operator 允许只由 field_mappings 提供，
        # 解析时会自动同步到独立字段（独立字段优先，为空才取 field_mappings）。
        # 落库前把同步后的值写回，保证「存储 / 详情展示 / 运行时解析」三者一致，
        # 否则详情会看到独立字段为空、field_mappings 有值的割裂状态。
        for field in (BKSEC_FIELD_RISK_ASSET, BKSEC_FIELD_TARGET_TYPE, BKSEC_FIELD_INITIAL_OWNER):
            value = str(getattr(config, field, "") or "")
            bksec_config[field] = value
            # 同步 field_mappings 中的同名项：它同时会渲染进事件体 fields，
            # 若与 SOPS 独立入参取值不同，会出现「入参与事件体不一致」
            for mapping in bksec_config.get("field_mappings") or []:
                if isinstance(mapping, dict) and mapping.get("key") == field:
                    mapping["value"] = value

    @staticmethod
    def _is_init_manual_event_table(validated_request_data: dict, rt_id: Optional[str]) -> bool:
        """仅允许内部 request_for_init 创建系统默认手工事件策略时跳过场景数据表授权校验。"""
        if (
            INIT_STRATEGY_REQUEST.get() is None
            or validated_request_data.get("source") != StrategySource.SYSTEM.value
            or not rt_id
        ):
            return False
        return Snapshot.objects.filter(
            system_id=get_builtin_asset_system_id(),
            resource_type_id=ResourceEnum.MANUAL_EVENT.id,
            join_data_type=JoinDataType.ASSET.value,
            status=SnapshotRunningStatus.RUNNING.value,
            bkbase_table_id=rt_id,
        ).exists()

    def _validate_strategy_data_permission(self, validated_request_data: dict):
        """
        校验策略配置中的系统和数据表是否在场景授权范围内
        """
        is_platform = validated_request_data.get("binding_type") == BindingType.PLATFORM_BINDING
        scene_id = None if is_platform else self.get_scene_id(validated_request_data)
        if scene_id is None and not is_platform:
            return

        strategy_type = validated_request_data.get("strategy_type")
        configs = validated_request_data.get("configs", {})
        data_source = configs.get("data_source", {})
        config_type = configs.get("config_type")

        if strategy_type == StrategyType.RULE.value:
            if is_platform and config_type != RuleAuditConfigType.LINK_TABLE.value:
                if config_type == RuleAuditConfigType.EVENT_LOG.value:
                    self._validate_platform_event_log(validated_request_data, {data_source["rt_id"]})
                else:
                    self._validate_platform_project_tables([data_source.get("rt_id")])
                return
            if (
                config_type == RuleAuditConfigType.BIZ_RT.value
                or config_type == RuleAuditConfigType.BUILD_ID_ASSET.value
            ):
                rt_id = data_source.get("rt_id")
                if not (
                    config_type == RuleAuditConfigType.BUILD_ID_ASSET.value
                    and self._is_init_manual_event_table(validated_request_data, rt_id)
                ):
                    self._check_table_permission(rt_id, scene_id)
            if config_type == RuleAuditConfigType.MINE_BIZ_RT.value:
                # MINE_BIZ_RT 类型：优先检查场景授权范围，不在范围内才校验用户权限
                rt_id = data_source.get("rt_id")
                if rt_id:
                    # 先检查是否在场景授权范围内
                    scene_table_ids = SceneDataFilter.get_table_ids(scene_id)
                    if rt_id not in set(scene_table_ids):
                        # 不在场景授权范围内，校验用户是否有权限使用此表
                        self._check_user_table_permission([rt_id])
                    # 用户有权限使用此表（或表在场景授权范围内），确保项目也有权限
                    self._ensure_project_permission([rt_id])
            if config_type == RuleAuditConfigType.EVENT_LOG.value:
                self._check_systems_permission(data_source.get("system_ids", []), scene_id)
            if config_type == RuleAuditConfigType.LINK_TABLE.value:

                link_table = data_source.get("link_table", {})
                link_table_uid = link_table.get("uid")
                link_table_version = link_table.get("version")

                if link_table_uid and link_table_version:
                    # 获取联表配置并校验其内部数据权限
                    self._validate_link_table_data_permission(
                        link_table_uid, link_table_version, scene_id, platform_strategy=validated_request_data
                    )

    @staticmethod
    def _validate_platform_event_log(strategy_data: dict, log_table_ids: set[str]):
        try:
            log_table_id = CollectorPlugin.build_collector_rt(strategy_data["namespace"])
        except (CollectorPlugin.DoesNotExist, MetaConfigNotExistException) as error:
            raise serializers.ValidationError({"rt_id": gettext("当前命名空间未配置操作日志采集结果表")}) from error
        if log_table_ids != {log_table_id}:
            raise serializers.ValidationError({"rt_id": gettext("操作日志结果表已变化，请重新选择后提交")})

        strategy_data["_uses_collector_log"] = True

    def _validate_platform_project_tables(self, rt_ids):
        """全局策略的普通结果表沿用审计项目的可用范围。"""
        table_ids = sorted({rt_id for rt_id in rt_ids if rt_id})
        if not table_ids:
            return
        try:
            if get_bkbase_version() == BKBaseVersion.V4:
                rows = bkbase_permissions.get_project_data()
                denied = set(table_ids) - {row["result_table_id"] for row in rows}
            else:
                result = bkbase_permissions.project_data_batch_check(
                    project_id=settings.BKBASE_PROJECT_ID,
                    action_id=UserAuthActionEnum.RT_QUERY.value,
                    object_ids=table_ids,
                )
                allowed = set(result["permissions"]) - set(result["no_permissions"])
                denied = set(table_ids) - allowed
        except Exception as error:
            raise serializers.ValidationError({"rt_id": gettext("审计项目数据权限校验失败")}) from error
        if denied:
            raise serializers.ValidationError({"rt_id": gettext("审计项目无权使用全局策略引用的结果表")})

    def _validate_link_table_data_permission(
        self,
        link_table_uid: str,
        link_table_version: int,
        scene_id: int | None,
        *,
        platform_strategy: dict | None = None,
    ):
        """校验联表内部数据的权限。无场景 ID 时使用平台策略数据权限。"""

        # 获取联表配置
        link_table = LinkTable.objects.filter(uid=link_table_uid, version=link_table_version).first()
        if not link_table:
            raise serializers.ValidationError(
                {"config": gettext("联表配置[%s:%s]不存在") % (link_table_uid, link_table_version)}
            )

        # 检查联表内部的数据表和系统权限
        config = link_table.config
        links = config.get("links", [])
        if not links:
            return

        v4_personal = get_bkbase_version() == BKBaseVersion.V4
        personal_ids = []
        platform_rt_ids = set()
        platform_log_table_ids = set()
        for link in links:
            for table_key in ("left_table", "right_table"):
                table = link.get(table_key, {})
                if not table:
                    continue
                table_type = table.get("table_type")
                if scene_id is None:
                    if table_type == LinkTableTableType.EVENT_LOG.value:
                        platform_log_table_ids.add(table.get("rt_id"))
                    elif table.get("rt_id"):
                        platform_rt_ids.add(table["rt_id"])
                    continue
                if table_type == LinkTableTableType.EVENT_LOG.value:
                    self._check_systems_permission(table.get("system_ids", []), scene_id)
                elif table_type in (LinkTableTableType.BIZ_RT.value, LinkTableTableType.BUILD_ID_ASSET.value):
                    self._check_table_permission(table.get("rt_id"), scene_id)
                elif table_type == LinkTableTableType.MINE_BIZ_RT.value:
                    # MINE_BIZ_RT 类型：优先检查场景授权范围，不在范围内才校验用户权限
                    rt_id = table.get("rt_id")
                    if rt_id:
                        if v4_personal:
                            personal_ids.append(rt_id)
                            continue
                        # 先检查是否在场景授权范围内
                        scene_table_ids = SceneDataFilter.get_table_ids(scene_id)
                        if rt_id not in set(scene_table_ids):
                            # 不在场景授权范围内，校验用户是否有权限使用此表
                            self._check_user_table_permission([rt_id])
                        # 用户有权限使用此表，确保项目也有权限
                        self._ensure_project_permission([rt_id])
        if scene_id is None:
            self._validate_platform_project_tables(platform_rt_ids)
            if platform_log_table_ids and platform_strategy is not None:
                self._validate_platform_event_log(platform_strategy, platform_log_table_ids)
        if personal_ids:
            scene_tables = set(SceneDataFilter.get_table_ids(scene_id))
            unchecked = [rt_id for rt_id in personal_ids if rt_id not in scene_tables]
            if unchecked:
                self._check_user_table_permission(unchecked)

    def _check_systems_permission(self, system_ids: list, scene_id: int):
        """校验系统是否在场景授权范围内"""
        from django.conf import settings

        from apps.meta.resources import SystemListAllResource

        if not system_ids:
            return

        # 检查系统权限
        try:
            # 获取场景下有权限的系统列表
            authorized_systems = SystemListAllResource().request(
                namespace=settings.DEFAULT_NAMESPACE,
                action_ids=ActionEnum.SEARCH_REGULAR_EVENT.id,
                scope_type=ScopeType.SCENE,
                scope_id=str(scene_id),
            )
            authorized_system_ids = {system["system_id"] for system in authorized_systems}
        except Exception:
            raise serializers.ValidationError({"system_ids": gettext("权限检查失败，无法验证系统在场景[%s]的授权范围") % scene_id})

        unauthorized_systems = [sid for sid in system_ids if sid not in authorized_system_ids]
        if unauthorized_systems:
            raise serializers.ValidationError(
                {"system_ids": gettext("系统[%s]不在场景[%s]的授权范围内") % (",".join(unauthorized_systems), scene_id)}
            )

    def _check_table_permission(self, rt_id: str, scene_id: int):
        """校验数据表是否在场景授权范围内"""
        from services.web.scene.data_filter import SceneDataFilter

        if not rt_id:
            return

        scene_table_ids = SceneDataFilter.get_table_ids(scene_id)

        if rt_id not in set(scene_table_ids):
            raise serializers.ValidationError({"rt_id": gettext("数据表[%s]不在场景[%s]的授权范围内") % (rt_id, scene_id)})

    def _check_user_table_permission(self, rt_ids: list):
        """
        校验当前用户是否有权限查询结果表
        """
        if get_bkbase_version() == BKBaseVersion.V4:
            return _check_v4_personal_table_permission(rt_ids, error_field="rt_id")
        username = get_request_username()
        if not username or not rt_ids:
            return

        # 去除空值和重复值
        rt_ids = list({rt for rt in rt_ids if rt})

        if not rt_ids:
            return
        for rt_id in rt_ids:
            try:
                result = bkbase_permissions.user_auth_check(
                    user_id=username,
                    action_id=UserAuthActionEnum.RT_QUERY.value,
                    object_id=rt_id,
                )
            except Exception as e:
                logger.warning("[StrategyPermissionCheck] 用户权限校验失败: %s", e)
                raise serializers.ValidationError({"rt_id": gettext("校验用户权限失败，无法验证数据表[%s]的权限") % rt_id})

            if not result:
                raise serializers.ValidationError({"rt_id": gettext("当前用户没有权限使用数据表[%s]") % rt_id})

    def _ensure_project_permission(self, result_table_ids: List[str]):
        """
        确保项目对结果表有权限，如果没有则进行授权
        注意：需要从结果表元数据获取 bk_biz_id，按业务分组调用 project_data_batch_add
        """
        if not result_table_ids or get_bkbase_version() == BKBaseVersion.V4:
            return

        # 1. 批量检查项目是否对这些结果表有权限
        try:
            check_result = bkbase_permissions.project_data_batch_check(
                project_id=settings.BKBASE_PROJECT_ID,
                action_id=UserAuthActionEnum.RT_QUERY.value,
                object_ids=result_table_ids,
            )
            no_permission_rt_ids = (
                set(check_result.get("no_permissions", [])) if isinstance(check_result, dict) else set()
            )
        except Exception as e:
            logger.error("[EnsureProjectPermission] 项目权限检查失败: %s", e)
            raise serializers.ValidationError({"config": gettext("项目数据权限校验失败，请联系管理员")})

        # 2. 对没有权限的表进行授权
        if no_permission_rt_ids:
            # 批量获取结果表的 bk_biz_id 元数据，按业务分组
            biz_rt_map = {}

            # 使用批量接口获取结果表元数据
            try:
                rts = bkbase_metadata.get_result_tables(result_table_ids=list(no_permission_rt_ids))
                for rt in rts:
                    rt_id = rt.get("result_table_id")
                    bk_biz_id = rt.get("bk_biz_id")
                    if rt_id and bk_biz_id:
                        biz_rt_map.setdefault(bk_biz_id, []).append(rt_id)
                    else:
                        logger.warning("[EnsureProjectPermission] 结果表[%s]缺少 bk_biz_id")
            except Exception as e:
                logger.error("[EnsureProjectPermission] 批量获取结果表元数据失败: %s", e)
                raise serializers.ValidationError(gettext("获取数据表元数据失败，请联系管理员"))

            # 按业务分组调用 project_data_batch_add
            for bk_biz_id, rt_ids in biz_rt_map.items():
                try:
                    bkbase_permissions.project_data_batch_add(
                        project_id=settings.BKBASE_PROJECT_ID,
                        bk_biz_id=bk_biz_id,
                        object_ids=rt_ids,
                    )
                except Exception as e:
                    logger.error("[EnsureProjectPermission] 项目权限授权失败: %s", e)
                    raise serializers.ValidationError({"config": gettext("项目对数据表[%s]授权失败，请联系管理员") % ",".join(rt_ids)})


class StrategyRuleSerializer(serializers.Serializer):
    """
    发现规则（StrategyRule）请求字段定义
    conditions 结构：{"where": WhereCondition 树, "having": HavingCondition 树}
    """

    rule_id = serializers.IntegerField(label=gettext_lazy("Rule ID"), required=False, allow_null=True)
    rule_name = serializers.CharField(
        label=gettext_lazy("Rule Name"), max_length=64, help_text=gettext_lazy("规则名称，策略内唯一")
    )
    conditions = serializers.DictField(
        label=gettext_lazy("Conditions"),
        required=True,
        help_text=gettext_lazy('{"where": {...}, "having": {...}}'),
    )
    risk_title = serializers.CharField(
        label=gettext_lazy("Risk Title"), required=False, allow_null=True, allow_blank=True, max_length=255
    )
    risk_level = serializers.ChoiceField(
        label=gettext_lazy("Risk Level"), choices=RiskLevel.choices, required=False, allow_null=True
    )
    risk_hazard = serializers.CharField(
        label=gettext_lazy("Risk Hazard"), required=False, allow_null=True, allow_blank=True
    )
    risk_guidance = serializers.CharField(
        label=gettext_lazy("Risk Guidance"), required=False, allow_null=True, allow_blank=True
    )
    processor = serializers.ListField(
        label=gettext_lazy("Processor"),
        child=serializers.IntegerField(label=gettext_lazy("Processor Group")),
        required=False,
        default=list,
        help_text=gettext_lazy("处理人通知组 ID 列表（场景策略使用）"),
    )
    follower = serializers.ListField(
        label=gettext_lazy("Follower"),
        child=serializers.IntegerField(label=gettext_lazy("Follower Group")),
        required=False,
        default=list,
        help_text=gettext_lazy("关注人通知组 ID 列表（场景策略使用）"),
    )
    deadline_config = serializers.DictField(
        label=gettext_lazy("Deadline Config"),
        required=False,
        default=dict,
        help_text=gettext_lazy("时限配置（enabled/duration/reminder/escalation），空 = 时限不启用"),
    )
    notice_template_config = serializers.DictField(
        label=gettext_lazy("Notice Template Config"),
        required=False,
        default=dict,
        help_text=gettext_lazy("策略自定义模板（mode: default|custom + 四渠道快照）"),
    )


class DispatchRuleSerializer(serializers.Serializer):
    """
    分派规则（DispatchRule）请求字段定义——仅全局策略使用，场景策略无此概念
    """

    rule_id = serializers.IntegerField(label=gettext_lazy("Rule ID"), required=False, allow_null=True)
    rule_name = serializers.CharField(
        label=gettext_lazy("Rule Name"), max_length=64, help_text=gettext_lazy("规则名称，策略内唯一")
    )
    conditions = serializers.DictField(
        label=gettext_lazy("Conditions"),
        required=False,
        allow_null=True,
        help_text=gettext_lazy("WhereCondition 条件树（field 为字段对象，结构同发现规则 where），空 dict = 默认兜底规则"),
    )
    target_scene_id = serializers.IntegerField(label=gettext_lazy("Target Scene ID"), help_text=gettext_lazy("分派目标场景"))
    processor = serializers.ListField(
        label=gettext_lazy("Processor"),
        child=serializers.IntegerField(label=gettext_lazy("Processor Group")),
        required=True,
        help_text=gettext_lazy("处理人通知组 ID 列表（全局策略用，通知组须属于目标场景）"),
    )
    follower = serializers.ListField(
        label=gettext_lazy("Follower"),
        child=serializers.IntegerField(label=gettext_lazy("Follower Group")),
        required=True,
        help_text=gettext_lazy("关注人通知组 ID 列表（全局策略用，通知组须属于目标场景）"),
    )
    confirmer = serializers.ListField(
        label=gettext_lazy("Confirmer"),
        child=serializers.IntegerField(label=gettext_lazy("Confirmer Group")),
        required=False,
        default=list,
        allow_empty=True,
        help_text=gettext_lazy("确认人通知组 ID 列表（仅 dispatch_mode=after_confirm 时必填，直接分派无需确认人）"),
    )
    dispatch_mode = serializers.ChoiceField(
        label=gettext_lazy("Dispatch Mode"), choices=DispatchMode.choices, default=DispatchMode.DIRECT
    )
    is_default = serializers.BooleanField(
        label=gettext_lazy("Is Default"), required=False, default=False, help_text=gettext_lazy("是否为默认分派规则")
    )
    deadline_config = serializers.DictField(
        label=gettext_lazy("Deadline Config"),
        required=False,
        default=dict,
        help_text=gettext_lazy("时限配置（enabled/duration/reminder/escalation），空 = 时限不启用"),
    )
    notice_template_config = serializers.DictField(
        label=gettext_lazy("Notice Template Config"),
        required=False,
        default=dict,
        help_text=gettext_lazy("策略自定义模板（mode: default|custom + 四渠道快照）"),
    )


class MultiRuleValidateMixin:
    """
    多规则校验 mixin：Create/Update 策略序列化器共用。

    1. 发现规则仅 rule 策略；每条规则 where/having 至少一个
    2. rule_name 策略内唯一
    3. having 聚合字段必须存在于策略级 select 聚合字段（SQL 构造 L2 列引用依赖）
    4. 分派规则仅全局策略（binding_type=platform_binding）可配；全局策略必须有默认分派规则（风险必有分派去处）
    5. 分派默认规则唯一；is_default 由 conditions 推导同步
    6. target_scene 存在且通知组属于目标场景
    """

    @staticmethod
    def _condition_tree_is_empty(node: Optional[dict]) -> bool:
        """条件树（dict 形态）递归判空：无叶子且子树全空"""
        if not node:
            return True
        if node.get("condition"):
            return False
        return all(MultiRuleValidateMixin._condition_tree_is_empty(sub) for sub in node.get("conditions") or [])

    @staticmethod
    def _walk_tree_leaves(node: Optional[dict]):
        """遍历条件树叶子（condition dict）"""
        if not node:
            return
        if node.get("condition"):
            yield node["condition"]
        for sub in node.get("conditions") or []:
            yield from MultiRuleValidateMixin._walk_tree_leaves(sub)

    @staticmethod
    def _validate_condition_tree(tree: Optional[dict], model_cls, label: str) -> None:
        """
        递归校验条件树结构（connector/field/operator/filter 类型与必填）
        """
        if not tree:
            return
        try:
            model_cls.model_validate(tree)
        except PydanticValidationError as exc:
            first = exc.errors()[0] if exc.errors() else {}
            loc = ".".join(str(item) for item in first.get("loc", []))
            msg = first.get("msg", str(exc))
            raise serializers.ValidationError(gettext("条件树[%s]结构非法（%s）：%s") % (label, loc, msg))

    def _check_rules(self, attrs: dict) -> dict:
        """校验发现规则集（attrs["rules"]）；由 Create/Update 序列化器在 validate() 中显式调用"""
        rules = attrs.get("rules") or []
        strategy_type = attrs.get("strategy_type")
        binding_type = attrs.get("binding_type")

        # 模型策略不允许有发现规则
        if strategy_type != StrategyType.RULE.value:
            if rules:
                raise serializers.ValidationError(gettext("发现规则仅支持规则审计策略（rule），模型策略无发现规则"))
            return attrs

        # 规则策略必须至少有一条发现规则
        if not rules:
            raise serializers.ValidationError(gettext("规则审计策略（strategy_type=rule）必须至少配置一条发现规则"))

        # 手写 SQL 不保证输出 strategy_rule_id，多条发现规则时风险侧会回退到首规则归因，
        # 破坏 first-match 与规则快照语义，因此多条发现规则禁止携带手写 SQL，由系统生成
        sql_value = attrs.get("sql")
        if sql_value and len(rules) > 1:
            raise serializers.ValidationError(gettext("策略配置了多条发现规则，不支持携带手写 SQL（sql），请移除后由系统自动生成"))

        # rule_name 策略内唯一
        names = [r.get("rule_name") for r in rules]
        if len(names) != len(set(names)):
            raise serializers.ValidationError(gettext("发现规则名称在策略内必须唯一"))

        # 拒绝重复 rule_id：同一 id 提交两次会被同步逻辑顺序覆盖
        rule_ids = [r.get("rule_id") for r in rules if r.get("rule_id")]
        if len(rule_ids) != len(set(rule_ids)):
            duplicated = sorted({rid for rid in rule_ids if rule_ids.count(rid) > 1})
            raise serializers.ValidationError(
                gettext("发现规则存在重复的 rule_id：%s") % ",".join(str(rid) for rid in duplicated)
            )

        # 策略级 select 的聚合字段集合（having 列引用的合法域）
        configs = attrs.get("configs")
        if not configs:
            raise serializers.ValidationError(gettext("携带发现规则（rules）时必须同时携带策略配置（configs）"))

        select_fields = configs.get("select") or []
        # 聚合字段身份集合：(table, raw_name, aggregate, keys)，与构造层
        # aggregate_field_identity 口径一致（含下钻 keys，避免校验通过、构造 500）
        aggregate_identities = {
            (f.get("table"), f.get("raw_name"), f.get("aggregate"), tuple(f.get("keys") or []))
            for f in select_fields
            if f.get("aggregate")
        }

        # 场景策略：规则级通知组按策略所属场景校验（全局策略 scene_id=None 自动跳过）
        scene_id = self.get_scene_id(attrs)
        for rule in rules:
            conditions = rule.get("conditions") or {}
            where_tree = conditions.get("where")
            having_tree = conditions.get("having")

            # 条件树结构校验（connector/field/operator/filter 类型与必填），前移 Pydantic 校验
            self._validate_condition_tree(where_tree, WhereCondition, "where")
            self._validate_condition_tree(having_tree, HavingCondition, "having")

            # where 允许为空：空 = 不过滤明细行（全量参与聚合），命中由 having 决定；
            # 但 where/having 二者皆空 = 恒真规则（全部事件命中），无检测意义，拒绝
            if self._condition_tree_is_empty(where_tree) and self._condition_tree_is_empty(having_tree):
                raise serializers.ValidationError(
                    gettext("规则[%s]的where与having不能同时为空（至少配置一个检测条件）") % rule.get("rule_name")
                )

            # having 叶子校验：字段必须带 aggregate 且存在于策略级 select 聚合字段
            for leaf in self._walk_tree_leaves(having_tree):
                field = (leaf or {}).get("field") or {}
                field_name = field.get("display_name") or field.get("field_name")
                if not field.get("aggregate"):
                    raise serializers.ValidationError(
                        gettext("规则[%s]的having条件字段[%s]必须为聚合字段") % (rule.get("rule_name"), field_name)
                    )
                field_identity = (
                    field.get("table"),
                    field.get("raw_name"),
                    field.get("aggregate"),
                    tuple(field.get("keys") or []),
                )
                if field_identity not in aggregate_identities:
                    raise serializers.ValidationError(
                        gettext("规则[%s]的having条件字段[%s]不存在于策略级select的聚合字段中") % (rule.get("rule_name"), field_name)
                    )
            # where 叶子校验：操作符合法
            for leaf in self._walk_tree_leaves(where_tree):
                # 聚合字段只能出现在 having 中
                field = (leaf or {}).get("field") or {}
                field_name = field.get("display_name") or field.get("field_name")
                if field.get("aggregate"):
                    raise serializers.ValidationError(
                        gettext("规则[%s]的where条件字段[%s]不能为聚合字段（聚合字段仅允许在having中使用）") % (rule.get("rule_name"), field_name)
                    )
                operator = (leaf or {}).get("operator")
                if operator and operator not in RuleAuditConditionOperator.values:
                    raise serializers.ValidationError(
                        gettext("规则[%s]的where条件操作符[%s]不合法") % (rule.get("rule_name"), operator)
                    )

            # 场景策略处理人必填（全局策略处理人在分派规则维护，rules[].processor 有意留空）
            if binding_type != BindingType.PLATFORM_BINDING and not rule.get("processor"):
                raise serializers.ValidationError(gettext("发现规则[%s]的processor不能为空") % rule.get("rule_name"))
            # 规则级通知组（processor/follower）：存在性 + 场景归属校验
            notice_group_ids = list(set((rule.get("processor") or []) + (rule.get("follower") or [])))
            self._validate_notice_groups("rules", notice_group_ids, scene_id)
            # 时限配置的升级用户组：存在性 + 场景归属（允许纯邮箱组）
            self._validate_escalation_user_group("rules", rule.get("deadline_config") or {}, scene_id)

        # 行级配置（无聚合字段）时禁 having（having 无聚合字段可引用）
        if not aggregate_identities:
            for rule in rules:
                conditions = rule.get("conditions") or {}
                if not self._condition_tree_is_empty(conditions.get("having")):
                    raise serializers.ValidationError(
                        gettext("策略select不含聚合字段（行级审计）时，规则[%s]不能配置having条件") % rule.get("rule_name")
                    )
        return attrs

    def _check_dispatch_rules(self, attrs: dict) -> dict:
        """校验分派规则集（attrs["dispatch_rules"]）；由 Create/Update 序列化器在 validate() 中显式调用"""
        dispatch_rules = attrs.get("dispatch_rules") or []
        binding_type = attrs.get("binding_type")

        if dispatch_rules and binding_type != BindingType.PLATFORM_BINDING:
            raise serializers.ValidationError(gettext("分派规则仅全局策略（binding_type=platform_binding）可配置"))

        if binding_type == BindingType.PLATFORM_BINDING:
            if not dispatch_rules:
                raise serializers.ValidationError(gettext("全局策略必须至少配置一条分派规则（含默认兜底规则）"))

            names = [r.get("rule_name") for r in dispatch_rules]
            if len(names) != len(set(names)):
                raise serializers.ValidationError(gettext("分派规则名称在策略内必须唯一"))

            # 拒绝重复 rule_id：同一 id 提交两次会被同步逻辑顺序覆盖
            dispatch_rule_ids = [r.get("rule_id") for r in dispatch_rules if r.get("rule_id")]
            if len(dispatch_rule_ids) != len(set(dispatch_rule_ids)):
                duplicated = sorted({rid for rid in dispatch_rule_ids if dispatch_rule_ids.count(rid) > 1})
                raise serializers.ValidationError(
                    gettext("分派规则存在重复的 rule_id：%s") % ",".join(str(rid) for rid in duplicated)
                )

            default_count = 0
            for rule in dispatch_rules:
                # 分派条件树结构校验（connector/field/operator/filter 类型与必填，field 为对象结构，同发现规则 where）
                self._validate_condition_tree(rule.get("conditions"), WhereCondition, "dispatch_conditions")
                # is_default 由 conditions 推导同步
                is_default = self._condition_tree_is_empty(rule.get("conditions"))
                rule["is_default"] = is_default
                if is_default:
                    default_count += 1
                # 处理人必填
                if not rule.get("processor"):
                    raise serializers.ValidationError(gettext("分派规则[%s]的processor不能为空") % rule.get("rule_name"))
                # 确认人仅"确认后分派"必填；直接分派无需确认人，清空避免脏数据
                if rule.get("dispatch_mode") == DispatchMode.AFTER_CONFIRM:
                    if not rule.get("confirmer"):
                        raise serializers.ValidationError(
                            gettext("分派规则[%s]的confirmer不能为空（确认后分派需配置确认人）") % rule.get("rule_name")
                        )
                else:
                    rule["confirmer"] = []
                # 目标场景存在性（软删过滤）
                if not Scene.objects.filter(scene_id=rule.get("target_scene_id"), is_deleted=False).exists():
                    raise serializers.ValidationError(
                        gettext("分派规则[%s]的目标场景[%s]不存在") % (rule.get("rule_name"), rule.get("target_scene_id"))
                    )
                # 通知组属于目标场景（processor/follower/confirmer 三者同属通知组 ID，统一校验）
                notice_group_ids = list(
                    set((rule.get("processor") or []) + (rule.get("follower") or []) + (rule.get("confirmer") or []))
                )
                self._validate_notice_groups("dispatch_rules", notice_group_ids, rule.get("target_scene_id"))
                # 分派规则时限配置的升级用户组按目标场景校验（允许纯邮箱组）
                self._validate_escalation_user_group(
                    "dispatch_rules", rule.get("deadline_config") or {}, rule.get("target_scene_id")
                )
            if default_count != 1:
                raise serializers.ValidationError(gettext("全局策略必须且仅能有一条默认分派规则（conditions 为空）"))
            # 分派条件字段合法域校验（select 字段 / 直连字段词表）
            self._check_dispatch_condition_fields(attrs)
        return attrs

    @staticmethod
    def _check_dispatch_condition_fields(attrs: dict) -> None:
        """
        分派条件字段合法域校验（field 为对象结构，同发现规则 where）：
        仅允许策略级 select 字段（display_name）
        """
        configs = attrs.get("configs") or {}
        select_names = {f.get("display_name") for f in configs.get("select") or [] if f.get("display_name")}
        if not select_names:
            # 非规则审计策略或未携带 configs（如部分更新场景）：无 select 词表，不做校验
            return
        for rule in attrs.get("dispatch_rules") or []:
            for leaf in MultiRuleValidateMixin._walk_tree_leaves(rule.get("conditions")):
                field = (leaf or {}).get("field") or {}
                display_name = field.get("display_name")
                if display_name in select_names:
                    continue
                raise serializers.ValidationError(
                    gettext("分派规则[%s]的条件字段[%s]不在可选范围内，可选字段：%s")
                    % (rule.get("rule_name"), display_name or field.get("raw_name"), ",".join(sorted(select_names)))
                )


class CreateStrategyRequestSerializer(StrategySerializer, MultiRuleValidateMixin, serializers.ModelSerializer):
    """
    Create Strategy
    """

    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"),
        required=False,
        allow_null=True,
        help_text=gettext_lazy("场景ID（binding_type=scene_binding 时必填），用于创建 ResourceBinding，不存入模型"),
    )
    binding_type = serializers.ChoiceField(
        label=gettext_lazy("绑定类型"),
        choices=BindingType.choices,
        required=False,
        allow_null=True,
        default=BindingType.SCENE_BINDING,
        help_text=gettext_lazy("策略绑定类型（scene_binding=场景策略 / platform_binding=全局策略），不存入模型"),
    )
    sql = serializers.CharField(
        label=gettext_lazy("Rule Audit SQL"),
        required=False,
        allow_blank=True,
        allow_null=True,
    )
    tags = serializers.ListField(
        label=gettext_lazy("Tags"), child=serializers.CharField(label=gettext_lazy("Tag Name")), default=list
    )
    event_basic_field_configs = serializers.ListField(
        label=gettext_lazy("Event Basic Field Configs"),
        child=EventBasicFieldSerializer(),
        default=list,
        allow_empty=True,
    )
    event_data_field_configs = serializers.ListField(
        label=gettext_lazy("Event Data Field Configs"), child=EventFieldSerializer(), default=list, allow_empty=True
    )
    event_evidence_field_configs = serializers.ListField(
        label=gettext_lazy("Event Evidence Field Configs"), child=EventFieldSerializer(), default=list, allow_empty=True
    )
    risk_meta_field_config = serializers.ListField(
        label=gettext_lazy("Risk Meta Field Config"), child=EventBasicFieldSerializer(), default=list, allow_empty=True
    )
    risk_level = serializers.ChoiceField(
        label=gettext_lazy("Risk Level"), choices=RiskLevel.choices, required=False, allow_null=True
    )
    risk_title = serializers.CharField(
        label=gettext_lazy("Risk Title"), required=False, allow_null=True, allow_blank=True
    )
    source = serializers.ChoiceField(
        label=gettext_lazy("Strategy Source"), choices=StrategySource.choices, default=StrategySource.USER
    )
    processor_groups = serializers.ListField(
        label=gettext_lazy("Processor Groups"),
        child=serializers.IntegerField(label=gettext_lazy("Processor Group")),
        required=False,
        allow_empty=True,
        default=list,
    )
    report_config = ReportConfigSerializer(required=False, allow_null=True)
    bksec_config = BkSecConfigSerializer(required=False, allow_null=True)
    rules = StrategyRuleSerializer(many=True, required=False, default=list)
    dispatch_rules = DispatchRuleSerializer(many=True, required=False, default=list)
    is_draft = serializers.BooleanField(
        label=gettext_lazy("Is Draft"),
        required=False,
        default=False,
        write_only=True,
        help_text=gettext_lazy("是否保存为草稿（草稿不部署，仅本地保存完整配置）"),
    )
    # 可见范围不再由前端配置：全局策略可见场景 = 分派规则目标场景并集

    def to_internal_value(self, data):
        """草稿保存时跳过所有字段级校验"""
        if data.get("is_draft") is True:
            # 只保留声明的字段，过滤掉客户端误传的多余字段
            allowed = set(self.Meta.fields) | {"is_draft", "binding_type", "scene_id", "rules", "dispatch_rules"}
            return {k: v for k, v in data.items() if k in allowed}
        return super().to_internal_value(data)

    class Meta:
        model = Strategy
        fields = [
            "namespace",
            "strategy_name",
            "control_id",
            "control_version",
            "strategy_type",
            "sql",
            "configs",
            "tags",
            "notice_groups",
            "description",
            "risk_level",
            "risk_hazard",
            "risk_guidance",
            "risk_title",
            "processor_groups",
            "event_basic_field_configs",
            "event_data_field_configs",
            "event_evidence_field_configs",
            "risk_meta_field_config",
            "source",
            "report_enabled",
            "report_auto_render",
            "report_config",
            "bksec_config",
            "scene_id",
            "binding_type",
            "rules",
            "dispatch_rules",
            "is_draft",
        ]

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        # binding_type 归一化 + 联动检查
        binding_type = data.get("binding_type") or BindingType.SCENE_BINDING
        if binding_type not in BindingType.values:
            raise serializers.ValidationError({"binding_type": gettext("不支持的策略绑定类型")})
        if binding_type == BindingType.SCENE_BINDING and not data.get("scene_id"):
            raise serializers.ValidationError(gettext("场景策略（binding_type=scene_binding）必须携带 scene_id"))
        if binding_type == BindingType.PLATFORM_BINDING and data.get("scene_id"):
            raise serializers.ValidationError(gettext("全局策略（binding_type=platform_binding）不允许携带 scene_id"))
        data["binding_type"] = binding_type
        # 重名检查
        if Strategy.objects.filter(strategy_name=data["strategy_name"]).exists():
            raise serializers.ValidationError(gettext("Strategy Name Duplicate"))
        # 草稿：额外校验 scene_id 存在性后返回
        if data.get("is_draft"):
            if binding_type == BindingType.SCENE_BINDING:
                if not Scene.objects.filter(scene_id=data["scene_id"], is_deleted=False).exists():
                    raise serializers.ValidationError({"scene_id": gettext("Scene Not Exists")})
            return data
        # 正式提交：全量校验
        self._validate_strategy_type(data)
        # check configs
        self._validate_configs(data)
        # check scene resources
        self._validate_scene_resources(data)
        # check event_basic_field_configs
        self._validate_event_basic_field_configs(data)
        # check report_config
        self._validate_report_config(data)
        # check bksec_config
        self._validate_bksec_config(data)
        # check strategy data permission (system & table authorization)
        self._validate_strategy_data_permission(data)
        # 多规则校验（发现规则 / 分派规则）
        self._check_rules(data)
        self._check_dispatch_rules(data)
        # 通知配置（时限 / 模板）结构校验
        from services.web.strategy_v2.notice_config_validator import (
            NoticeConfigError,
            validate_all_notice_configs,
        )

        try:
            validate_all_notice_configs(data.get("rules"), data.get("dispatch_rules"), strategy_data=data)
        except NoticeConfigError:
            raise serializers.ValidationError(gettext("通知配置校验失败")) from None
        return data


class _BkSecSyncNoticeSerializer(serializers.ModelSerializer):
    """插件同步失败时带上说明和已回退的 bksec_config。成功时响应字段保持不变。"""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        message = getattr(instance, "bksec_sync_message", "") or ""
        if message:
            data["bksec_sync_message"] = message
            data["bksec_config"] = instance.bksec_config or {}
        return data


class CreateStrategyResponseSerializer(_BkSecSyncNoticeSerializer):
    """
    Create Strategy
    """

    class Meta:
        model = Strategy
        fields = ["strategy_id", "strategy_name"]


class UpdateStrategyRequestSerializer(StrategySerializer, MultiRuleValidateMixin, serializers.ModelSerializer):
    """
    Update Strategy
    """

    sql = serializers.CharField(
        label=gettext_lazy("Rule Audit SQL"),
        required=False,
        allow_blank=True,
        allow_null=True,
    )
    tags = serializers.ListField(
        label=gettext_lazy("Tags"), child=serializers.CharField(label=gettext_lazy("Tag Name")), default=list
    )
    strategy_id = serializers.IntegerField(label=gettext_lazy("Strategy ID"))
    event_basic_field_configs = serializers.ListField(
        label=gettext_lazy("Event Basic Field Configs"),
        child=EventBasicFieldSerializer(),
        default=list,
        allow_empty=True,
    )
    event_data_field_configs = serializers.ListField(
        label=gettext_lazy("Event Data Field Configs"), child=EventFieldSerializer(), default=list, allow_empty=True
    )
    event_evidence_field_configs = serializers.ListField(
        label=gettext_lazy("Event Evidence Field Configs"), child=EventFieldSerializer(), default=list, allow_empty=True
    )
    risk_meta_field_config = serializers.ListField(
        label=gettext_lazy("Risk Meta Field Config"), child=EventBasicFieldSerializer(), default=list, allow_empty=True
    )
    risk_title = serializers.CharField(
        label=gettext_lazy("Risk Title"), required=False, allow_null=True, allow_blank=True
    )
    source = serializers.ChoiceField(
        label=gettext_lazy("Strategy Source"), choices=StrategySource.choices, default=StrategySource.USER
    )
    processor_groups = serializers.ListField(
        label=gettext_lazy("Processor Groups"),
        child=serializers.IntegerField(label=gettext_lazy("Processor Group")),
        required=False,
        allow_empty=True,
        default=list,
    )
    risk_level = serializers.ChoiceField(
        label=gettext_lazy("Risk Level"), choices=RiskLevel.choices, required=False, allow_null=True
    )
    report_config = ReportConfigSerializer(required=False, allow_null=True)
    bksec_config = BkSecConfigSerializer(required=False, allow_null=True)
    rules = StrategyRuleSerializer(many=True, required=False, default=list)
    dispatch_rules = DispatchRuleSerializer(many=True, required=False, default=list)
    is_draft = serializers.BooleanField(
        label=gettext_lazy("Is Draft"),
        required=False,
        allow_null=True,
        default=None,
        write_only=True,
        help_text=gettext_lazy("仅草稿策略可传：true=保存草稿更新（不部署），false=提交为正式策略（触发部署）；不传=维持现状"),
    )

    def to_internal_value(self, data):
        """草稿保存时跳过所有字段级校验"""
        if data.get("is_draft") is True:
            # 只保留声明的字段，过滤掉客户端误传的多余字段
            allowed = set(self.Meta.fields) | {"is_draft", "binding_type", "scene_id", "rules", "dispatch_rules"}
            return {k: v for k, v in data.items() if k in allowed}
        return super().to_internal_value(data)

    class Meta:
        model = Strategy
        # 若有可变化的字段需要触发远程更新，需要同步修改远程更新的字段列表 REMOTE_UPDATE_FIELDS
        fields = [
            "namespace",
            "strategy_id",
            "strategy_name",
            "control_id",
            "control_version",
            "strategy_type",
            "sql",
            "configs",
            "tags",
            "notice_groups",
            "description",
            "risk_level",
            "risk_hazard",
            "risk_guidance",
            "risk_title",
            "processor_groups",
            "event_basic_field_configs",
            "event_data_field_configs",
            "event_evidence_field_configs",
            "risk_meta_field_config",
            "source",
            "report_enabled",
            "report_auto_render",
            "report_config",
            "bksec_config",
            "rules",
            "dispatch_rules",
            "is_draft",
        ]

    def get_scene_id(self, validated_request_data: dict) -> int | None:
        return self._get_strategy_scene_id(validated_request_data.get("strategy_id"))

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        # 草稿保存（is_draft=true）：跳过业务校验，仅保留重名检查；提交（is_draft=false）走全量校验
        if data.get("is_draft") is True:
            if (
                Strategy.objects.filter(strategy_name=data["strategy_name"])
                .exclude(strategy_id=data["strategy_id"])
                .exists()
            ):
                raise serializers.ValidationError(gettext("Strategy Name Duplicate"))
            return data
        # check type
        self._validate_strategy_type(data)
        # 因此 ResourceBinding 查不到，视为 PLATFORM_BINDING的草稿策略提交，其他情况都会有ResourceBinding记录
        db_binding_type = (
            ResourceBinding.objects.filter(
                resource_type=ResourceVisibilityType.STRATEGY,
                resource_id=str(data["strategy_id"]),
            )
            .values_list("binding_type", flat=True)
            .first()
        )
        if db_binding_type is None:
            db_binding_type = BindingType.PLATFORM_BINDING
        data["binding_type"] = db_binding_type
        # check name
        if (
            Strategy.objects.filter(strategy_name=attrs["strategy_name"])
            .exclude(strategy_id=attrs["strategy_id"])
            .exists()
        ):
            raise serializers.ValidationError(gettext("Strategy Name Duplicate"))
        # check configs
        self._validate_configs(data)
        # check scene resources
        self._validate_scene_resources(data)
        # check event_basic_field_configs
        self._validate_event_basic_field_configs(data)
        # check report_config
        self._validate_report_config(data)
        # check bksec_config
        self._validate_bksec_config(data)
        # check strategy(system & table authorization)
        self._validate_strategy_data_permission(data)
        # 多规则校验（发现规则 / 分派规则）
        self._check_rules(data)
        self._check_dispatch_rules(data)
        # 通知配置（时限 / 模板）结构校验
        from services.web.strategy_v2.notice_config_validator import (
            NoticeConfigError,
            validate_all_notice_configs,
        )

        try:
            validate_all_notice_configs(data.get("rules"), data.get("dispatch_rules"), strategy_data=data)
        except NoticeConfigError:
            raise serializers.ValidationError(gettext("通知配置校验失败")) from None
        return data


class UpdateStrategyResponseSerializer(_BkSecSyncNoticeSerializer):
    """
    Update Strategy
    """

    class Meta:
        model = Strategy
        fields = ["strategy_id", "strategy_name"]


class ListStrategyRequestSerializer(serializers.Serializer):
    """
    List Strategy
    """

    namespace = serializers.CharField(label=gettext_lazy("Namespace"))
    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"),
        required=False,
        allow_null=True,
        help_text=gettext_lazy("按场景过滤策略,可见范围为指定场景/全场景的全局策略"),
    )
    system_id = serializers.CharField(
        label=gettext_lazy("系统ID"),
        required=False,
        allow_null=True,
        allow_blank=True,
        help_text=gettext_lazy("按系统过滤策略，可见范围为指定系统/全系统的全局策略"),
    )
    binding_type = serializers.ChoiceField(
        label=gettext_lazy("绑定类型"),
        choices=BindingType.choices,
        required=False,
        allow_null=True,
        allow_blank=True,
        help_text=gettext_lazy("筛选策略绑定类型（scene_binding=场景策略 / platform_binding=全局策略）"),
    )
    strategy_id = serializers.CharField(label=gettext_lazy("Strategy ID"), required=False)
    strategy_name = serializers.CharField(label=gettext_lazy("Strategy Name"), required=False)
    tag = serializers.CharField(label=gettext_lazy("Tag"), required=False)
    status = serializers.CharField(label=gettext_lazy("Status"), required=False)
    report_status = serializers.CharField(
        label=gettext_lazy("事件调查报告状态"),
        required=False,
        help_text="可选值: %s，多个用逗号分隔" % ", ".join(f"{value}({label})" for value, label in StrategyReportStatus.choices),
    )
    bksec_enabled = serializers.CharField(
        label=gettext_lazy("BKSEC 发单是否启用"),
        required=False,
        allow_null=True,
        allow_blank=True,
        help_text="可选值: true,false，多个用逗号分隔（如 true,false），任一命中即返回；" "true=已启用，false=未启用（含未配置）",
    )
    order_field = serializers.CharField(label=gettext_lazy("排序字段"), required=False, allow_null=True, allow_blank=True)
    order_type = serializers.ChoiceField(
        label=gettext_lazy("排序方式"),
        required=False,
        allow_null=True,
        allow_blank=True,
        choices=OrderTypeChoices.choices,
    )
    link_table_uid = serializers.CharField(label=gettext_lazy("Link Table UID"), required=False)
    strategy_type = serializers.CharField(label=gettext_lazy("Strategy Type"), required=False)
    dispatch_scene_id = serializers.IntegerField(
        label=gettext_lazy("分派场景ID"),
        required=False,
        allow_null=True,
        help_text=gettext_lazy("按分派场景过滤，返回对该场景可见的全局策略"),
    )
    updated_by = serializers.CharField(
        label=gettext_lazy("更新人"),
        required=False,
        allow_blank=True,
    )

    def validate_report_status(self, value: str) -> str:
        if not value:
            return value
        valid_values = {choice[0] for choice in StrategyReportStatus.choices}
        invalid_values = [v for v in value.split(",") if v and v not in valid_values]
        if invalid_values:
            raise serializers.ValidationError(gettext_lazy("无效的报告状态值: %s") % ", ".join(invalid_values))
        return value

    def validate_bksec_enabled(self, value: str) -> str:
        """只接受 true/false（逗号分隔多选），其余值直接报错，避免静默忽略导致筛选结果不符预期"""

        if not value:
            return value
        invalid_values = [v for v in value.split(",") if v and v.strip().lower() not in ("true", "false")]
        if invalid_values:
            raise serializers.ValidationError(gettext_lazy("无效的 BKSEC 启用状态值: %s") % ", ".join(invalid_values))
        return value

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        # split into array
        for key, val in data.items():
            if key in [
                "namespace",
                "order_field",
                "order_type",
                "scene_id",
                "system_id",
                "binding_type",
                "dispatch_scene_id",
                "updated_by",
            ]:
                continue
            data[key] = [i for i in val.split(",") if i] if val else []
        # order
        if attrs.get("order_field") and attrs.get("order_type"):
            attrs["order_field"] = (
                f"-{attrs['order_field']}" if attrs.get("order_type") == OrderTypeChoices.DESC else attrs["order_field"]
            )
        else:
            attrs.pop("order_field", None)
            attrs.pop("order_type", None)
        return data


class ListStrategyAllRequestSerializer(serializers.Serializer):
    """策略 all 接口请求参数（根据scope_type和scope_id过滤）"""

    binding_type = serializers.ChoiceField(
        label=gettext_lazy("绑定类型"),
        choices=BindingType.choices,
        required=False,
        allow_null=True,
        allow_blank=True,
        help_text=gettext_lazy("可选：platform_binding=平台级，scene_binding=场景级；不传时默认平台级"),
    )
    scope_type = serializers.ChoiceField(
        label=gettext_lazy("范围类型"),
        choices=ScopeType.choices,
        required=False,
        allow_null=True,
        help_text=gettext_lazy("可选：scene=场景，cross_scene=跨场景，system=系统，cross_system=跨系统"),
    )
    scope_id = serializers.CharField(
        label=gettext_lazy("范围ID"),
        required=False,
        allow_blank=True,
        allow_null=True,
        help_text=gettext_lazy("scope_type=scene/system 时必填，对应场景ID/系统ID"),
    )

    def validate(self, attrs: dict) -> dict:

        scope_type = attrs.get("scope_type")
        scope_id = attrs.get("scope_id")
        if not scope_type:
            attrs.pop("scope_type", None)
            attrs.pop("scope_id", None)
            return attrs
        if not scope_id and scope_type in {ScopeType.SCENE, ScopeType.SYSTEM}:
            raise serializers.ValidationError({"scope_id": gettext("scope_type 为 scene/system 时必须携带 scope_id")})
        return attrs


class StrategyToolSerializer(serializers.ModelSerializer):
    class Meta:
        model = StrategyTool
        fields = [
            "field_name",
            "field_source",
            "tool_uid",
            "tool_version",
        ]


class StrategyVisibilitySerializer(serializers.Serializer):
    """策略绑定可见范围回显（只读；全局策略的可见场景由分派规则目标场景自动派生，不支持配置）"""

    binding_type = serializers.ChoiceField(
        choices=BindingType.choices, required=False, allow_null=True, label=gettext_lazy("绑定类型")
    )
    visibility_type = serializers.ChoiceField(
        choices=VisibilityScope.choices, required=False, allow_null=True, label=gettext_lazy("可见范围类型")
    )
    scene_ids = serializers.ListField(child=serializers.IntegerField(), required=False, label=gettext_lazy("可见场景ID列表"))
    system_ids = serializers.ListField(child=serializers.CharField(), required=False, label=gettext_lazy("可见系统ID列表"))


class SceneRiskCountSerializer(serializers.Serializer):
    """单个场景的风险数"""

    scene_id = serializers.IntegerField(label=gettext_lazy("Scene ID"))
    risk_count = serializers.IntegerField(label=gettext_lazy("Risk Count"))


class ListStrategyResponseSerializer(serializers.ModelSerializer):
    """
    List Strategy
    """

    tags = serializers.SerializerMethodField()
    risk_count = serializers.IntegerField(label=gettext_lazy("Risk Count"))
    scene_risk_counts = serializers.SerializerMethodField(label=gettext_lazy("Scene Risk Counts"))
    tools = StrategyToolSerializer(many=True, read_only=True)
    report_status = serializers.SerializerMethodField(
        label=gettext_lazy("事件调查报告状态"),
    )
    visibility = StrategyVisibilitySerializer(required=False, allow_null=True, label=gettext_lazy("可见范围"))

    def get_tags(self, obj):
        """
        从预加载的策略标签关系中获取tag_id列表
        """
        if hasattr(obj, 'prefetched_tags'):
            # 使用预加载的数据
            return [tag_rel.tag_id for tag_rel in obj.prefetched_tags]
        else:
            # 回退方案：直接使用关系查询
            return list(obj.tags.values_list('tag_id', flat=True))

    def get_report_status(self, instance):
        if not instance.report_enabled:
            return StrategyReportStatus.DISABLED.value
        elif instance.report_auto_render:
            return StrategyReportStatus.AUTO.value
        return StrategyReportStatus.MANUAL.value

    def get_scene_risk_counts(self, instance):
        if not hasattr(instance, 'scene_risk_counts'):
            return []
        return instance.scene_risk_counts

    class Meta:
        model = Strategy
        exclude = ["backend_data", "report_config"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["event_data_field_configs"] = merge_select_field_type(instance, data.get("event_data_field_configs", []))
        return data


class StrategyInfoSerializer(serializers.ModelSerializer):
    """
    Strategy Info
    """

    class Meta:
        model = Strategy
        fields = [
            "namespace",
            "strategy_id",
            "strategy_name",
            "control_id",
            "control_version",
            "is_formal",
            "source",
            "notice_groups",
            "risk_level",
            "risk_hazard",
            "risk_guidance",
            "risk_title",
            "processor_groups",
            "report_enabled",
            "report_auto_render",
            "report_config",
            "bksec_config",
        ]


class StrategyRuleInfoSerializer(serializers.ModelSerializer):
    """
    发现规则只读回显序列化器（策略详情使用）
    """

    class Meta:
        model = StrategyRule
        fields = [
            "rule_id",
            "rule_name",
            "conditions",
            "risk_title",
            "risk_level",
            "risk_hazard",
            "risk_guidance",
            "processor",
            "follower",
            "deadline_config",
            "notice_template_config",
        ]


class DispatchRuleInfoSerializer(serializers.ModelSerializer):
    """
    分派规则只读回显序列化器（策略详情使用）
    """

    class Meta:
        model = DispatchRule
        fields = [
            "rule_id",
            "rule_name",
            "conditions",
            "target_scene_id",
            "processor",
            "follower",
            "confirmer",
            "dispatch_mode",
            "is_default",
            "deadline_config",
            "notice_template_config",
        ]


class StrategyDetailSerializer(serializers.ModelSerializer):
    """
    策略详情序列化器

    返回策略全量配置（包含 report_config），用于策略编辑页面。
    与 ListStrategyResponseSerializer 保持返回逻辑一致。
    """

    tags = serializers.SerializerMethodField()
    tools = StrategyToolSerializer(many=True, read_only=True)
    rules = serializers.SerializerMethodField()
    dispatch_rules = serializers.SerializerMethodField()
    visibility = StrategyVisibilitySerializer(required=False, allow_null=True, label=gettext_lazy("可见范围"))

    def get_tags(self, obj):
        """
        获取策略关联的 tag_id 列表
        """
        return list(obj.tags.values_list('tag_id', flat=True))

    def get_rules(self, obj):
        """
        按 rule_order 顺序回显未软删的发现规则
        """
        rules = list(obj.rules.filter(is_deleted=False))
        order_index = {rid: idx for idx, rid in enumerate(obj.rule_order or [])}
        rules.sort(key=lambda r: order_index.get(r.rule_id, len(order_index)))
        return StrategyRuleInfoSerializer(rules, many=True).data

    def get_dispatch_rules(self, obj):
        """
        按 dispatch_rule_order 顺序回显未软删的分派规则
        """
        rules = list(obj.dispatch_rules.filter(is_deleted=False))
        order_index = {rid: idx for idx, rid in enumerate(obj.dispatch_rule_order or [])}
        rules.sort(key=lambda r: order_index.get(r.rule_id, len(order_index)))
        return DispatchRuleInfoSerializer(rules, many=True).data

    class Meta:
        model = Strategy
        fields = "__all__"

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["event_data_field_configs"] = merge_select_field_type(instance, data.get("event_data_field_configs", []))
        return data


class StrategyProviderSerializer(serializers.ModelSerializer):
    """
    用于 Provider 的策略快照/Schema 序列化器
    - 显式声明 strategy_id 为可写普通字段，便于在 Schema 中展示
    """

    strategy_id = serializers.IntegerField(label=gettext_lazy("Strategy ID"))

    class Meta:
        model = Strategy
        fields = [
            "namespace",
            "strategy_id",
            "strategy_name",
            "control_id",
            "control_version",
            "strategy_type",
            "configs",
            "sql",
            "link_table_uid",
            "link_table_version",
            "status",
            "status_msg",
            "backend_data",
            "notice_groups",
            "processor_groups",
            "description",
            "risk_level",
            "risk_hazard",
            "risk_guidance",
            "risk_title",
            "event_basic_field_configs",
            "event_data_field_configs",
            "event_evidence_field_configs",
            "risk_meta_field_config",
            "is_formal",
        ]


class ToggleStrategyRequestSerializer(serializers.Serializer):
    """
    Toggle Strategy
    """

    strategy_id = serializers.IntegerField(label=gettext_lazy("Strategy ID"))
    toggle = serializers.BooleanField(label=gettext_lazy("Toggle"))


class ListStrategyTagsResponseSerializer(serializers.Serializer):
    """
    List Strategy Tags
    """

    tag_id = serializers.CharField(label=gettext_lazy("Tag ID"))
    tag_name = serializers.CharField(label=gettext_lazy("Tag Name"))
    strategy_count = serializers.IntegerField(label=gettext_lazy("Strategy Count"))


class ListStrategyTagsRequestSerializer(serializers.Serializer):
    """List Strategy Tags Request"""

    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"), required=False, allow_null=True, help_text=gettext_lazy("按场景过滤策略标签；平台视角不传")
    )
    system_id = serializers.CharField(
        label=gettext_lazy("系统ID"),
        required=False,
        allow_null=True,
        allow_blank=True,
        help_text=gettext_lazy("按系统过滤策略标签（系统视角）"),
    )
    binding_type = serializers.ChoiceField(
        label=gettext_lazy("绑定类型"),
        choices=BindingType.choices,
        required=False,
        allow_null=True,
        allow_blank=True,
        help_text=gettext_lazy("筛选策略绑定类型（scene_binding=场景策略 / platform_binding=全局策略）"),
    )


class StrategyTagResourceSerializer(serializers.Serializer):
    """Serializer for IAM strategy tag resource snapshot."""

    id = serializers.IntegerField(label=gettext_lazy("ID"))
    tag_id = serializers.IntegerField(label=gettext_lazy("Tag ID"))
    strategy_id = serializers.IntegerField(label=gettext_lazy("Strategy ID"))


class AggConditionSerializer(serializers.Serializer):
    """
    Agg Condition
    """

    key = serializers.CharField(label=gettext_lazy("Key"))
    value = serializers.ListField(label=gettext_lazy("Value"), child=serializers.CharField())
    method = serializers.ChoiceField(label=gettext_lazy("Method"), choices=StrategyOperator.choices)
    condition = serializers.ChoiceField(label=gettext_lazy("Condition"), choices=ConnectorChoices.choices)


class AlgorithmsSerializer(serializers.Serializer):
    """
    Algorithms
    """

    method = serializers.ChoiceField(label=gettext_lazy("Method"), choices=StrategyAlgorithmOperator.choices)
    threshold = serializers.IntegerField(label=gettext_lazy("Threshold"))


class DetectsSerializer(serializers.Serializer):
    """
    Detects
    """

    count = serializers.IntegerField(label=gettext_lazy("Count"))
    alert_window = serializers.IntegerField(label=gettext_lazy("Alert Window"))


class BKMStrategySerializer(serializers.Serializer):
    """
    BKM Strategy
    """

    agg_condition = AggConditionSerializer(label=gettext_lazy("Condition"), many=True)
    agg_dimension = serializers.ListField(label=gettext_lazy("Dimension"), child=serializers.CharField())
    agg_interval = serializers.IntegerField(label=gettext_lazy("Interval"), min_value=BKMONITOR_AGG_INTERVAL_MIN)
    algorithms = AlgorithmsSerializer(label=gettext_lazy("Algorithms"), many=True)
    detects = DetectsSerializer(label=gettext_lazy("Detects"))


class GetStrategyFieldValueRequestSerializer(serializers.Serializer):
    """
    Get Strategy Field Value
    """

    namespace = serializers.CharField(label=gettext_lazy("Namespace"))
    field_name = serializers.CharField(label=gettext_lazy("Field Name"))
    system_id = serializers.CharField(label=gettext_lazy("System ID"), required=False)


class GetStrategyFieldValueResponseSerializer(serializers.Serializer):
    """
    Get Strategy Field Value
    """

    label = serializers.CharField(label=gettext_lazy("Label"))
    value = serializers.CharField(label=gettext_lazy("Value"))
    children = serializers.ListField(label=gettext_lazy("Children"), required=False)


class ListStrategyFieldsRequestSerializer(serializers.Serializer):
    """
    List Strategy Fields
    """

    namespace = serializers.CharField(label=gettext_lazy("Namespace"))
    system_id = serializers.CharField(label=gettext_lazy("System ID"), required=False)
    action_id = serializers.CharField(label=gettext_lazy("Action ID"), required=False)


class ListStrategyFieldsResponseSerializer(serializers.Serializer):
    """
    List Strategy Fields
    """

    field_name = serializers.CharField(label=gettext_lazy("Field Name"))
    description = serializers.CharField(label=gettext_lazy("Description"))
    field_type = serializers.CharField(label=gettext_lazy("Field Type"))
    is_dimension = serializers.BooleanField(label=gettext_lazy("Dimension"))


class GetStrategyCommonResponseSerializer(serializers.Serializer):
    """
    Get Strategy Common
    """

    strategy_operator = ChoiceListSerializer(label=gettext_lazy("Strategy Operator"), many=True)
    filter_operator = ChoiceListSerializer(label=gettext_lazy("Filter Operator"), many=True)
    algorithm_operator = ChoiceListSerializer(label=gettext_lazy("Filter Operator"), many=True)
    table_type = ChoiceListSerializer(label=gettext_lazy("Table Type"), many=True)
    strategy_status = ChoiceListSerializer(label=gettext_lazy("Strategy Status"), many=True)
    offset_unit = ChoiceListSerializer(label=gettext_lazy("Offset Unit"), many=True)
    mapping_type = ChoiceListSerializer(label=gettext_lazy("Mapping Type"), many=True)
    risk_level = ChoiceListSerializer(label=gettext_lazy("Risk Level"), many=True)
    strategy_type = ChoiceListSerializer(label=gettext_lazy("Strategy Type"), many=True)
    link_table_join_type = ChoiceListSerializer(label=gettext_lazy("Link Table Join Type"), many=True)
    link_table_table_type = ChoiceListSerializer(label=gettext_lazy("Link Table Table Type"), many=True)
    rule_audit_aggregate_type = ChoiceListSerializer(label=gettext_lazy("Rule Audit Aggregate Type"), many=True)
    rule_audit_field_type = ChoiceListSerializer(label=gettext_lazy("Rule Audit Field Type"), many=True)
    rule_audit_config_type = ChoiceListSerializer(label=gettext_lazy("Rule Audit Config Type"), many=True)
    rule_audit_source_type = ChoiceListSerializer(label=gettext_lazy("Rule Audit Source Type"), many=True)
    rule_audit_condition_operator = ChoiceListSerializer(label=gettext_lazy("Rule Audit Condition Operator"), many=True)
    rule_audit_where_connector = ChoiceListSerializer(label=gettext_lazy("Rule Audit Where Connector"), many=True)


class AIOPSDataSourceFilterSerializer(serializers.Serializer):
    """
    AIOPS Data Source Filter
    """

    key = serializers.CharField(label=gettext_lazy("Field Name"))
    method = serializers.ChoiceField(label=gettext_lazy("Method"), choices=FilterOperator.choices)
    value = serializers.ListField(label=gettext_lazy("Value"), child=serializers.CharField())
    connector = serializers.ChoiceField(label=gettext_lazy("Connector"), choices=FilterConnector.choices)


class AIOPSDataSourceFieldsSerializer(serializers.Serializer):
    """
    Fields
    """

    field_name = serializers.CharField(label=gettext_lazy("Field Name"))
    source_field = serializers.CharField(label=gettext_lazy("Source Field"))


class AIOPSDataSourceSerializer(serializers.Serializer):
    """
    Data Source
    """

    source_type = serializers.ChoiceField(label=gettext_lazy("Source Type"), choices=FlowDataSourceNodeType.choices)
    result_table_id = serializers.CharField(label=gettext_lazy("Result Table ID"))
    bk_biz_id = serializers.CharField(
        label=gettext_lazy("BK Biz ID"), allow_null=True, allow_blank=True, required=False
    )
    filter_config = AIOPSDataSourceFilterSerializer(label=gettext_lazy("Filter Config"), many=True)
    fields = serializers.JSONField(label=gettext_lazy("Fields"))


class ScheduleConfigSerializer(serializers.Serializer):
    """
    Schedule Config
    """

    count_freq = serializers.IntegerField(label=gettext_lazy("Schedule Period"), min_value=1)
    schedule_period = serializers.ChoiceField(label=gettext_lazy("Schedule Period Unit"), choices=OffsetUnit.choices)

    def validate(self, attr: dict) -> dict:
        data = super().validate(attr)
        if any(
            [
                data["schedule_period"] == OffsetUnit.HOUR and data["count_freq"] > STRATEGY_SCHEDULE_TIME * 24,
                data["schedule_period"] == OffsetUnit.DAY and data["count_freq"] > STRATEGY_SCHEDULE_TIME,
            ]
        ):
            raise SchedulePeriodInvalid()
        return data


class AIOPSSceneConfigSerializer(ScheduleConfigSerializer):
    """
    AIOPS Scene Config
    """

    ...


class AIOPSConfigSerializer(serializers.Serializer):
    """
    AIOPS Config
    """

    data_source = AIOPSDataSourceSerializer(label=gettext_lazy("Data Source"))
    config_type = serializers.ChoiceField(label=gettext_lazy("配置类型"), choices=TableType.choices)
    aiops_config = AIOPSSceneConfigSerializer(label=gettext_lazy("AIOPS Config"), required=False)
    variable_config = serializers.ListField(label=gettext_lazy("方案参数"), required=False, child=serializers.JSONField())


class ListTablesRequestSerializer(serializers.Serializer):
    """
    List Tables

    V4 直接返回结果表；bkbase_namespace 作为 dataset_list_raw 的路径项目名，bk_biz_id 已不参与业务层级。
    """

    table_type = serializers.ChoiceField(label=gettext_lazy("Table Type"), choices=ListTableType.choices)
    namespace = serializers.CharField(label=gettext_lazy("Namespace"), required=False)
    bkbase_namespace = serializers.RegexField(r"^[A-Za-z0-9_-]+$", required=False)
    scene_id = serializers.CharField(
        label=gettext_lazy("Scene ID"),
        required=False,
        allow_null=True,
        allow_blank=True,
        help_text=gettext_lazy("场景ID（场景策略按场景收敛；全局策略不传返回平台视角全量）"),
    )
    bk_biz_id = serializers.CharField(label=gettext_lazy("业务 ID"), required=False)


class ListTableProjectsRequestSerializer(serializers.Serializer):
    """目录沿用审计空间与场景边界，不接收外部租户或用户身份。"""

    namespace = serializers.CharField(required=False, default=settings.DEFAULT_NAMESPACE)
    scene_id = serializers.IntegerField(required=False, min_value=1)
    table_type = serializers.ChoiceField(choices=["BizRt", "BuildIn", "MineBizRt"], default="BizRt")


class ListProjectTablesRequestSerializer(ListTableProjectsRequestSerializer):
    """显式选择一个真实 BKBase 项目，禁止空项目回退为全量读取。"""

    bkbase_namespace = serializers.RegexField(r"^[A-Za-z0-9_-]+$", required=True)
    table_type = serializers.ChoiceField(choices=["BizRt", "BuildIn", "MineBizRt"])


def validate_rt_fields_table_id(value):
    if get_bkbase_version() == BKBaseVersion.V4 and not bkbase_metadata.is_valid_result_table_id(value):
        raise serializers.ValidationError(gettext("结果表 ID 格式错误，请传入“业务ID_表名”格式的逻辑表 ID"))
    return value


class GetRTFieldsRequestSerializer(serializers.Serializer):
    """
    Get RT Fields
    """

    table_id = serializers.CharField(label=gettext_lazy("Table ID"), validators=[validate_rt_fields_table_id])


class GetRTMetaRequestSerializer(serializers.Serializer):
    """
    Get RT Meta
    """

    table_id = serializers.CharField(label=gettext_lazy("Table ID"))


class GetRTLastDataRequestSerializer(serializers.Serializer):
    namespace = serializers.CharField(max_length=32)
    table_id = serializers.RegexField(r"\A[A-Za-z0-9_]+\Z", max_length=255, label=gettext_lazy("Table ID"))
    limit = serializers.IntegerField(label=gettext_lazy("Limit"), required=False, default=5, min_value=1, max_value=100)
    preview_context = serializers.ChoiceField(choices=["strategy", "link_table"])
    binding_type = serializers.ChoiceField(choices=[BindingType.SCENE_BINDING, BindingType.PLATFORM_BINDING])
    scene_id = serializers.IntegerField(required=False, min_value=1)
    strategy_id = serializers.IntegerField(required=False, min_value=1)
    # 联表和权限绑定按原始字符串存储 UID，仅校验格式，避免 UUID 转字符串时补入连字符。
    link_table_uid = serializers.CharField(
        required=False, max_length=64, validators=[serializers.UUIDField().run_validation]
    )
    link_table_version = serializers.IntegerField(required=False, min_value=1)
    table_type = serializers.ChoiceField(choices=LinkTableTableType.choices)
    system_ids = serializers.CharField(required=False, max_length=8192)

    def validate(self, attrs):
        platform = attrs["binding_type"] == BindingType.PLATFORM_BINDING
        strategy = attrs["preview_context"] == "strategy"
        link_uid = attrs.get("link_table_uid")
        link_version = attrs.get("link_table_version")
        if platform and (not strategy or attrs.get("scene_id")):
            raise serializers.ValidationError(gettext_lazy("Invalid platform preview context"))
        if not strategy and (attrs.get("strategy_id") or link_version):
            raise serializers.ValidationError(gettext_lazy("Invalid link table preview context"))
        if strategy and bool(link_uid) != bool(link_version):
            raise serializers.ValidationError(gettext_lazy("Link table preview requires both UID and version"))
        attrs["system_ids"] = attrs["system_ids"].split(",") if "system_ids" in attrs else []
        return attrs


class BulkGetRTFieldsRequestSerializer(serializers.Serializer):
    """
    Bulk Get RT Fields
    """

    table_ids = serializers.CharField(
        label=gettext_lazy("Table IDS"), help_text=gettext_lazy("Multiple separated by commas")
    )

    def validate_table_ids(self, value):
        # 分发并发请求前校验整批，避免部分表已开始查询才发现非法 ID。
        table_ids = list(dict.fromkeys(value.split(",")))
        for table_id in table_ids:
            validate_rt_fields_table_id(table_id)
        return table_ids


class GetRTFieldsResponseSerializer(serializers.Serializer):
    """
    Get RT Fields
    """

    label = serializers.CharField(label=gettext_lazy("Label"))
    value = serializers.CharField(label=gettext_lazy("value"))
    alias = serializers.CharField(label=gettext_lazy("Alias"))
    field_type = serializers.CharField(label=gettext_lazy("Field Type"))
    spec_field_type = serializers.CharField(label=gettext_lazy("Spec Field Type"))
    property = serializers.DictField(label=gettext_lazy("Property"))


class BulkGetRTFieldsResponseSerializer(serializers.Serializer):
    """
    Bulk Get RT Fields
    """

    table_id = serializers.CharField(label=gettext_lazy("Table ID"))
    fields = serializers.ListField(child=GetRTFieldsResponseSerializer())


class GetStrategyStatusRequestSerializer(serializers.Serializer):
    """
    Get Strategy Status
    """

    strategy_ids = serializers.CharField(label=gettext_lazy("Strategy IDs"))

    def validate_strategy_ids(self, strategy_ids: str) -> List[int]:
        try:
            return [int(s) for s in strategy_ids.split(",") if s]
        except ValueError:
            raise serializers.ValidationError(gettext("Strategy ID Invalid"))


class RetryStrategyRequestSerializer(serializers.Serializer):
    """
    Retry Strategy
    """

    strategy_id = serializers.IntegerField(label=gettext_lazy("Strategy ID"))


class GetEventInfoFieldsRequestSerializer(serializers.Serializer):
    """
    Get Event Info Fields
    """

    strategy_id = serializers.IntegerField(label=gettext_lazy("Strategy ID"), required=False)


class EventInfoFieldSerializer(serializers.Serializer):
    """
    Get Event Info Fields
    """

    field_name = serializers.CharField(label=gettext_lazy("Name"))
    display_name = serializers.CharField(label=gettext_lazy("Display Name"))
    description = serializers.CharField(label=gettext_lazy("Description"), allow_blank=True)
    example = serializers.CharField(label=gettext_lazy("Example"), allow_blank=True, allow_null=True)
    is_show = serializers.BooleanField(label=gettext_lazy("是否展示"), default=True)
    duplicate_field = serializers.BooleanField(label=gettext_lazy("是否去重字段"), default=False, required=False)

    def to_internal_value(self, data):
        # example 可能是 list 或 bool，均转换为字符串进行展示
        example = data["example"]
        try:
            if isinstance(example, (list, dict)):
                data["example"] = json.dumps(example)
        except Exception:  # NOCC:broad-except(需要处理所有错误)
            pass
        finally:
            data["example"] = str(example)
        return super().to_internal_value(data)


class GetEventInfoFieldsResponseSerializer(serializers.Serializer):
    """
    Get Event Info Fields
    """

    event_basic_field_configs = serializers.ListField(
        label=gettext_lazy("Event Basic Field Configs"), child=EventInfoFieldSerializer()
    )
    event_data_field_configs = serializers.ListField(
        label=gettext_lazy("Event Data Field Configs"), child=EventInfoFieldSerializer(), required=False
    )
    event_evidence_field_configs = serializers.ListField(
        label=gettext_lazy("Event Evidence Field Configs"), child=EventInfoFieldSerializer(), required=False
    )
    risk_meta_field_config = serializers.ListField(
        label=gettext_lazy("Risk Meta Field Config"), child=EventInfoFieldSerializer(), required=False
    )


class GetStrategyDisplayInfoRequestSerializer(serializers.Serializer):
    strategy_ids = serializers.CharField(label=gettext_lazy("Strategy IDs"))

    def validate_strategy_ids(self, strategy_ids: str) -> List[int]:
        try:
            return [int(s) for s in strategy_ids.split(",") if s]
        except ValueError:
            raise serializers.ValidationError(gettext("Strategy ID Invalid"))


class LinkTableInfoSerializer(serializers.ModelSerializer):
    """
    LinkTable Info
    """

    class Meta:
        model = LinkTable
        fields = ["namespace", "uid", "name", "version", "description"]


class LinkTableConfigTableSerializer(serializers.Serializer):
    """
    联表配置表
    """

    rt_id = serializers.CharField(label=gettext_lazy("Result Table ID"))
    table_type = serializers.ChoiceField(label=gettext_lazy("Table Type"), choices=LinkTableTableType.choices)
    display_name = serializers.CharField(
        label=gettext_lazy("Display Name"), required=False, allow_blank=True, allow_null=True
    )
    system_ids = serializers.ListField(
        label=gettext_lazy("System IDs"), child=serializers.CharField(max_length=64), required=False
    )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs["table_type"] == LinkTableTableType.EVENT_LOG and not attrs.get("system_ids"):
            raise serializers.ValidationError(gettext("System IDs is required"))
        # display_name 默认值为 rt_id
        if not attrs.get("display_name"):
            attrs["display_name"] = attrs["rt_id"]
        return attrs


class LinkTableLinkFieldInfoSerializer(serializers.Serializer):
    """
    联表连接字段信息
    """

    field_name = serializers.CharField(label=gettext_lazy("Field Name"))
    display_name = serializers.CharField(
        label=gettext_lazy("Display Name"), default=None, allow_blank=True, allow_null=True
    )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        # display_name 默认值为 field_name
        if not attrs.get("display_name"):
            attrs["display_name"] = attrs["field_name"]
        return attrs


class LinkTableLinkFieldSerializer(serializers.Serializer):
    """
    联表连接字段
    """

    left_field = LinkTableLinkFieldInfoSerializer(label=gettext_lazy("Left Table Field"))
    right_field = LinkTableLinkFieldInfoSerializer(label=gettext_lazy("Right Table Field"))


class LinkTableLinkSerializer(serializers.Serializer):
    """
    联表连接配置
    """

    join_type = serializers.ChoiceField(label=gettext_lazy("Join Type"), choices=LinkTableJoinType)
    link_fields = serializers.ListField(
        label=gettext_lazy("Link Fields"), child=LinkTableLinkFieldSerializer(), allow_empty=False
    )
    left_table = LinkTableConfigTableSerializer(label=gettext_lazy("Left Table"))
    right_table = LinkTableConfigTableSerializer(label=gettext_lazy("Right Table"))


class LinkTableConfigSerializer(serializers.Serializer):
    """
    联表配置
    """

    links = serializers.ListField(label=gettext_lazy("Links"), child=LinkTableLinkSerializer(), allow_empty=False)


class LinkTableDataPermissionMixin:
    """联表配置中系统和数据表授权校验 Mixin"""

    def _get_link_table_scene_id(self, attrs: dict) -> int | None:
        """获取联表关联的场景ID"""
        # 创建时直接从请求数据中获取
        scene_id = attrs.get("scene_id")
        if scene_id is not None:
            return scene_id
        # 更新时查绑定的场景
        uid = attrs.get("uid")
        if uid:
            return (
                ResourceBindingScene.objects.filter(
                    scene__is_deleted=False,
                    binding__resource_type=ResourceVisibilityType.LINK_TABLE,
                    binding__resource_id=str(uid),
                )
                .values_list("scene_id", flat=True)
                .first()
            )
        return None

    def _validate_link_table_data_permission(self, attrs: dict):
        """
        校验联表配置中的系统和数据表是否在场景授权范围内
        """
        from django.conf import settings

        from apps.meta.resources import SystemListAllResource
        from services.web.scene.data_filter import SceneDataFilter

        scene_id = self._get_link_table_scene_id(attrs)
        if scene_id is None:
            return

        config = attrs.get("config")
        if not config:
            return

        links = config.get("links", [])
        if not links:
            return

        # 收集权限检查所需的数据
        all_system_ids = set()
        all_rt_ids = set()
        mine_biz_rt_ids = set()
        for link in links:
            for table_key in ("left_table", "right_table"):
                table = link.get(table_key, {})
                if not table:
                    continue
                table_type = table.get("table_type")
                if table_type == LinkTableTableType.EVENT_LOG.value:
                    for sid in table.get("system_ids", []):
                        if sid:
                            all_system_ids.add(sid)

                if (
                    table_type == RuleAuditConfigType.BIZ_RT.value
                    or table_type == RuleAuditConfigType.BUILD_ID_ASSET.value
                ):
                    rt_id = table.get("rt_id")
                    if rt_id:
                        all_rt_ids.add(rt_id)

                # MINE_BIZ_RT 类型：收集需要校验用户权限的 rt_id
                if table_type == LinkTableTableType.MINE_BIZ_RT.value:
                    rt_id = table.get("rt_id")
                    if rt_id:
                        mine_biz_rt_ids.add(rt_id)

        # 校验系统授权
        if all_system_ids:

            # 使用 SystemListAllResource 检查系统权限
            try:
                authorized_systems = SystemListAllResource().request(
                    namespace=settings.DEFAULT_NAMESPACE,
                    action_ids=ActionEnum.SEARCH_REGULAR_EVENT.id,
                    scope_type=ScopeType.SCENE,
                    scope_id=str(scene_id),
                )
                authorized_system_ids = {system["system_id"] for system in authorized_systems}
            except Exception:
                # 如果权限检查失败，默认拒绝所有系统访问（安全原则：默认拒绝）
                raise serializers.ValidationError({"config": gettext("权限检查失败，无法验证系统在场景[%s]的授权范围") % scene_id})

            unauthorized_systems = sorted(all_system_ids - authorized_system_ids)
            if unauthorized_systems:
                raise serializers.ValidationError(
                    {"config": gettext("系统[%s]不在场景[%s]的授权范围内") % (",".join(unauthorized_systems), scene_id)}
                )

        # 校验数据表授权
        if all_rt_ids:
            scene_table_ids = SceneDataFilter.get_table_ids(scene_id)
            scene_table_ids_set = set(scene_table_ids)
            unauthorized_tables = sorted(all_rt_ids - scene_table_ids_set)
            if unauthorized_tables:
                raise serializers.ValidationError(
                    {"config": gettext("数据表[%s]不在场景[%s]的授权范围内") % (",".join(unauthorized_tables), scene_id)}
                )

        # 校验用户对结果表的权限（MINE_BIZ_RT 类型）
        if mine_biz_rt_ids:
            # 先检查是否在场景授权范围内
            scene_table_ids = set(SceneDataFilter.get_table_ids(scene_id))
            if get_bkbase_version() == BKBaseVersion.V4:
                unchecked = mine_biz_rt_ids - scene_table_ids
                if unchecked:
                    self._check_user_table_permission(sorted(unchecked))
            else:
                for rt_id in mine_biz_rt_ids:
                    if rt_id not in scene_table_ids:
                        self._check_user_table_permission([rt_id])
            # 确保项目对结果表有权限（在循环外统一调用，避免重复）
            self._ensure_project_permission(list(mine_biz_rt_ids))

    def _ensure_project_permission(self, result_table_ids: List[str]):
        """
        确保项目对结果表有权限，如果没有则进行授权
        """
        if not result_table_ids or get_bkbase_version() == BKBaseVersion.V4:
            return

        # 1. 批量检查项目是否对这些结果表有权限
        try:
            check_result = bkbase_permissions.project_data_batch_check(
                project_id=settings.BKBASE_PROJECT_ID,
                action_id=UserAuthActionEnum.RT_QUERY.value,
                object_ids=result_table_ids,
            )
            no_permission_rt_ids = (
                set(check_result.get("no_permissions", [])) if isinstance(check_result, dict) else set()
            )
        except Exception as e:
            logger.error("[LinkTableEnsureProjectPermission] 项目权限检查失败: %s", e)
            raise serializers.ValidationError(gettext("项目数据权限校验失败，请联系管理员"))

        # 2. 对没有权限的表进行授权（需要获取 bk_biz_id 并按业务分组）
        if no_permission_rt_ids:
            # 批量获取结果表的 bk_biz_id 元数据，按业务分组
            biz_rt_map = {}

            # 使用批量接口获取结果表元数据
            try:
                rts = bkbase_metadata.get_result_tables(result_table_ids=list(no_permission_rt_ids))
                for rt in rts:
                    rt_id = rt.get("result_table_id")
                    bk_biz_id = rt.get("bk_biz_id")
                    if rt_id and bk_biz_id:
                        biz_rt_map.setdefault(bk_biz_id, []).append(rt_id)
                    else:
                        logger.warning("[LinkTableEnsureProjectPermission] 结果表[%s]缺少 bk_biz_id")
            except Exception as e:
                logger.error("[LinkTableEnsureProjectPermission] 批量获取结果表元数据失败: %s", e)
                raise serializers.ValidationError(gettext("获取数据表元数据失败，请联系管理员"))

            # 按业务分组调用 project_data_batch_add
            for bk_biz_id, rt_ids in biz_rt_map.items():
                try:
                    bkbase_permissions.project_data_batch_add(
                        project_id=settings.BKBASE_PROJECT_ID,
                        bk_biz_id=bk_biz_id,
                        object_ids=rt_ids,
                    )
                except Exception as e:
                    logger.error("[LinkTableEnsureProjectPermission] 项目权限授权失败: %s", e)
                    raise serializers.ValidationError({"config": gettext("项目对数据表[%s]授权失败，请联系管理员") % ",".join(rt_ids)})

    def _check_user_table_permission(self, rt_ids: list):
        """
        校验当前用户是否有权限查询结果表
        """
        if get_bkbase_version() == BKBaseVersion.V4:
            return _check_v4_personal_table_permission(rt_ids, error_field="config")
        username = get_request_username()
        if not username or not rt_ids:
            return

        # 去除空值和重复值
        rt_ids = list({rt for rt in rt_ids if rt})

        if not rt_ids:
            return
        for rt_id in rt_ids:
            # API 调用可能失败，需要捕获异常
            try:
                result = bkbase_permissions.user_auth_check(
                    user_id=username,
                    action_id=UserAuthActionEnum.RT_QUERY.value,
                    object_id=rt_id,
                )
            except Exception as e:
                from blueapps.utils.logger import logger

                logger.warning("[LinkTablePermissionCheck] 用户权限校验失败: %s", e)
                raise serializers.ValidationError({"config": gettext("校验用户权限失败，无法验证数据表[%s]的权限") % rt_id})

            # API 调用成功，检查用户是否有权限
            if not result:
                raise serializers.ValidationError({"config": gettext("当前用户没有权限使用数据表[%s]") % rt_id})


class CreateLinkTableRequestSerializer(LinkTableDataPermissionMixin, serializers.ModelSerializer):
    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"), required=True, help_text="场景ID，用于创建 ResourceBinding，不存入模型"
    )
    tags = serializers.ListField(
        label=gettext_lazy("Tags"), child=serializers.CharField(label=gettext_lazy("Tag Name")), default=list
    )
    config = LinkTableConfigSerializer(label=gettext_lazy("Link Table Config"))

    class Meta:
        model = LinkTable
        fields = ["namespace", "name", "config", "description", "tags", "scene_id"]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        namespace = attrs.get('namespace')
        name = attrs.get('name')
        # 联合唯一校验
        if LinkTable.objects.filter(namespace=namespace, name=name).exists():
            raise LinkTableNameExist()
        # 校验联表配置中的系统和数据表授权
        self._validate_link_table_data_permission(attrs)

        return attrs


class CreateLinkTableResponseSerializer(serializers.ModelSerializer):
    class Meta:
        model = LinkTable
        fields = [
            "uid",
            "version",
        ]


class UpdateLinkTableRequestSerializer(LinkTableDataPermissionMixin, serializers.ModelSerializer):
    tags = serializers.ListField(
        label=gettext_lazy("Tags"), child=serializers.CharField(label=gettext_lazy("Tag Name")), required=False
    )
    config = LinkTableConfigSerializer(label=gettext_lazy("Link Table Config"), required=False)

    class Meta:
        model = LinkTable
        fields = ["namespace", "uid", "name", "tags", "config", "description"]
        extra_kwargs = {
            "name": {"required": False},
            "description": {"required": False},
        }

    def validate(self, attrs):
        attrs = super().validate(attrs)
        # 获取关键字段
        namespace = attrs.get('namespace')
        name = attrs.get('name')
        uid = attrs.get('uid')

        # 联合唯一校验
        if LinkTable.objects.filter(namespace=namespace, name=name).exclude(uid=uid).exists():
            raise LinkTableNameExist()
        # 校验联表配置中的系统和数据表权限
        self._validate_link_table_data_permission(attrs)

        return attrs


class UpdateLinkTableResponseSerializer(serializers.ModelSerializer):
    class Meta:
        model = LinkTable
        fields = [
            "uid",
            "version",
        ]


class TagsReqSerializer(serializers.Serializer):
    tags = serializers.CharField(label=gettext_lazy("Tags"), required=False, help_text=gettext_lazy("逗号分隔的标签ID列表"))

    def validate_tags(self, tags: str) -> List[int]:
        return [int(tag) for tag in tags.split(",") if tag and tag.isdigit()] if tags else []


class ListLinkTableRequestSerializer(OrderSerializer, TagsReqSerializer):
    order_field = serializers.ChoiceField(
        label=gettext_lazy("排序字段"),
        required=False,
        allow_null=True,
        allow_blank=True,
        choices=ListLinkTableSortField.choices,
    )

    namespace = serializers.CharField(label=gettext_lazy("Namespace"))
    scene_id = serializers.IntegerField(label=gettext_lazy("场景ID"), required=True, help_text="按场景过滤联表")
    name__contains = serializers.CharField(label=gettext_lazy("Link Table Name"), required=False)
    created_by = serializers.CharField(label=gettext_lazy("Created By"), required=False)
    updated_by = serializers.CharField(label=gettext_lazy("Updated By"), required=False)
    no_tag = serializers.BooleanField(label=gettext_lazy("No Tag"), default=False)
    uid = serializers.CharField(label=gettext_lazy("Link Table UID"), required=False)


class ListLinkTableAllRequestSerializer(serializers.Serializer):
    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"),
        required=False,
        allow_null=True,
        help_text=gettext_lazy("按场景过滤联表；不传返回全部（全局策略平台视角）"),
    )


class ListLinkTableAllResponseSerializer(serializers.ModelSerializer):
    class Meta:
        model = LinkTable
        fields = ["uid", "name", "version"]


class ListLinkTableResponseSerializer(serializers.ModelSerializer):
    tags = serializers.ListField(
        label=gettext_lazy("Tags"), child=serializers.IntegerField(label=gettext_lazy("Tag ID"))
    )
    strategy_count = serializers.IntegerField(label=gettext_lazy("Strategy Count"))
    need_update_strategy = serializers.BooleanField(label=gettext_lazy("Need Update Strategy"))

    class Meta:
        model = LinkTable
        exclude = ["config"]


class GetLinkTableRequestSerializer(serializers.Serializer):
    uid = serializers.CharField(label=gettext_lazy("Link Table UID"))
    version = serializers.IntegerField(label=gettext_lazy("Version"), required=False)


class GetLinkTableResponseSerializer(serializers.ModelSerializer):
    tags = serializers.ListField(
        label=gettext_lazy("Tags"), child=serializers.IntegerField(label=gettext_lazy("Tag ID"))
    )

    class Meta:
        model = LinkTable
        fields = "__all__"


class ListLinkTableTagsResponseSerializer(serializers.Serializer):
    """
    List Link Table Tags
    """

    tag_id = serializers.CharField(label=gettext_lazy("Tag ID"))
    tag_name = serializers.CharField(label=gettext_lazy("Tag Name"))
    link_table_count = serializers.IntegerField(label=gettext_lazy("Link Table Count"))


class ListLinkTableTagsRequestSerializer(serializers.Serializer):
    """List Link Table Tags Request"""

    scene_id = serializers.IntegerField(label=gettext_lazy("场景ID"), required=True, help_text="按场景过滤联表标签")


class RuleAuditFieldSerializer(serializers.Serializer):
    """
    Rule Audit Field
    """

    table = serializers.CharField(label=gettext_lazy("Table"))
    raw_name = serializers.CharField(label=gettext_lazy("Raw Name"))
    display_name = serializers.CharField(label=gettext_lazy("Display Name"))
    field_type = serializers.ChoiceField(label=gettext_lazy("Field Type"), choices=RuleAuditFieldType.choices)
    aggregate = serializers.ChoiceField(
        label=gettext_lazy("Aggregate"), choices=RuleAuditAggregateType.choices, allow_null=True, default=None
    )
    remark = serializers.CharField(label=gettext_lazy("Remark"), required=False, default="", allow_blank=True)
    keys = serializers.ListField(
        label=gettext_lazy("Keys"), child=serializers.CharField(), required=False, allow_empty=True, default=list
    )


class RuleAuditLinkTableSerializer(serializers.Serializer):
    """
    Rule Audit Link Table
    """

    uid = serializers.CharField(label=gettext_lazy("UID"))
    version = serializers.IntegerField(label=gettext_lazy("Version"))


class RuleAuditDataSourceSerializer(serializers.Serializer):
    """
    Rule Audit DataSource
    """

    source_type = serializers.ChoiceField(label=gettext_lazy("Source Type"), choices=RuleAuditSourceType.choices)
    rt_id = serializers.CharField(label=gettext_lazy("Result Table ID"), required=False, allow_blank=True)
    system_ids = serializers.ListField(
        label=gettext_lazy("System ID"), child=serializers.CharField(), required=False, allow_empty=True
    )
    link_table = RuleAuditLinkTableSerializer(label=gettext_lazy("Link Table"), required=False, allow_null=True)
    display_name = serializers.CharField(
        label=gettext_lazy("Display Name"), required=False, allow_blank=True, allow_null=True
    )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        # display_name 默认值为 rt_id
        if attrs.get("rt_id") and not attrs.get("display_name"):
            attrs['display_name'] = attrs['rt_id']
        return attrs


class RuleAuditConditionSerializer(serializers.Serializer):
    """
    Rule Audit Condition
    """

    field = RuleAuditFieldSerializer(label=gettext_lazy("Field"))
    operator = serializers.ChoiceField(label=gettext_lazy("Operator"), choices=RuleAuditConditionOperator.choices)
    filter = serializers.JSONField(
        label="Filter",
        default="",
        help_text=gettext_lazy("单个筛选值，可以是字符串、整数或浮点数"),
    )
    filters = serializers.ListField(
        label="Filters",
        child=serializers.JSONField(),
        default=list,
        help_text=gettext_lazy("多个筛选值，每个值可以是字符串、整数或浮点数"),
        allow_empty=True,
    )


class RuleAuditWhereSerializer(serializers.Serializer):
    """
    Rule Audit Where
    """

    index = serializers.IntegerField(label=gettext_lazy("Index"), required=False, default=0)
    connector = serializers.ChoiceField(
        label=gettext_lazy("Connector"),
        choices=RuleAuditWhereConnector.choices,
        default=RuleAuditWhereConnector.AND.value,
    )
    conditions = serializers.ListField(
        label=gettext_lazy("Conditions"), child=serializers.DictField(), required=False, allow_empty=True
    )
    condition = RuleAuditConditionSerializer(label=gettext_lazy("Condition"), required=False)

    def to_internal_value(self, instance):
        """
        自定义序列化逻辑: 递归解析 conditions
        """

        ret = super().to_internal_value(instance)

        # 递归处理 conditions
        conditions = instance.get('conditions', [])
        ret['conditions'] = [RuleAuditWhereSerializer(condition, context=self.context).data for condition in conditions]

        return ret

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs.get("condition") and attrs.get("conditions"):
            raise serializers.ValidationError(
                gettext("Rule Audit Where can not have condition and conditions at the same time")
            )
        return attrs


class RuleAuditHavingSerializer(RuleAuditWhereSerializer):
    def to_internal_value(self, instance):
        """
        自定义序列化逻辑: 递归解析 conditions
        """

        ret = super().to_internal_value(instance)

        # 递归处理 conditions
        conditions = instance.get('conditions', [])
        ret['conditions'] = [
            RuleAuditHavingSerializer(condition, context=self.context).data for condition in conditions
        ]

        return ret

    def validate(self, attrs):
        """如果 condition 存在，检查其 field 中的 aggregate"""
        attrs = super().validate(attrs)
        condition = attrs.get("condition", {})
        if condition:
            field = condition.get('field', {})
            if field and 'aggregate' in field and not field['aggregate']:
                raise serializers.ValidationError(gettext("Field in having condition must have aggregate set to True"))
        return attrs


class RuleAuditSerializer(serializers.Serializer):
    """
    Rule Audit
    """

    config_type = serializers.ChoiceField(
        label=gettext_lazy("Rule Audit Config Type"), choices=RuleAuditConfigType.choices
    )
    data_source = RuleAuditDataSourceSerializer(label=gettext_lazy("Rule Audit Data Source"))
    select = serializers.ListField(
        label=gettext_lazy("Rule Audit Select"), child=RuleAuditFieldSerializer(), allow_empty=False
    )
    where = RuleAuditWhereSerializer(label=gettext_lazy("Rule Audit Where"), required=False, allow_null=True)
    having = RuleAuditHavingSerializer(label=gettext_lazy("Rule Audit Having"), required=False, allow_null=True)
    schedule_config = ScheduleConfigSerializer(label=gettext_lazy("Rule Audit Schedule Config"), required=False)

    def _normalize_empty_clause(self, clause: dict | None) -> dict | None:
        # 传了 None 或者空容器 => 直接视为没有 where / having
        if not clause:
            return None

        # 分别取出单条件 / 多条件
        single = clause.get("condition")
        multiple = clause.get("conditions")

        # 如果二者都"空"（None、空 dict、空 list 都算）
        if not single and not multiple:
            return None
        return clause

    def validate(self, attrs):
        attrs = super().validate(attrs)

        attrs["where"] = self._normalize_empty_clause(attrs.get("where"))
        attrs["having"] = self._normalize_empty_clause(attrs.get("having"))

        # display_name 是输出字段的全域标识（SQL 列名 md5 源、event_data 的 JSON 键、
        # 事件映射/having 身份锚点），重复会导致同名列冲突与 event_data 键覆盖，必须唯一
        display_names = [field["display_name"] for field in attrs["select"]]
        duplicated = {name for name in display_names if display_names.count(name) > 1}
        if duplicated:
            raise serializers.ValidationError(
                gettext("select 字段 display_name 必须唯一，重复字段：%s") % ",".join(sorted(duplicated))
            )

        # 高层校验：确保 config_type 与 data_source 的业务逻辑匹配
        # 1. 日志需要指定 rt_id,system_ids
        # 2. 资产和其他数据需要指定 rt_id
        # 3. 个人有权限的结果表需要指定 rt_id
        # 4. 联表需要指定 link_table
        config_type = attrs["config_type"]
        data_source = attrs["data_source"]
        match config_type:
            case RuleAuditConfigType.EVENT_LOG.value:
                if not (data_source.get("rt_id") and data_source.get("system_ids")):
                    raise serializers.ValidationError(
                        gettext("Config type: %s need rt_id and system_ids") % config_type
                    )
            case (
                RuleAuditConfigType.BUILD_ID_ASSET.value
                | RuleAuditConfigType.BIZ_RT.value
                | RuleAuditConfigType.MINE_BIZ_RT.value
            ):
                if not data_source.get("rt_id"):
                    raise serializers.ValidationError(gettext("Config type: %s need rt_id") % config_type)
            case RuleAuditConfigType.LINK_TABLE.value:
                if not data_source.get("link_table"):
                    raise serializers.ValidationError(gettext("Config type: %s need link_table") % config_type)
        # 校验 schedule_config 和 data_source
        source_type = data_source["source_type"]
        schedule_config = attrs.get("schedule_config")
        if source_type == RuleAuditSourceType.BATCH and not schedule_config:
            raise serializers.ValidationError(gettext("Batch rule audit need schedule_config"))
        if (
            source_type == RuleAuditSourceType.BATCH
            and get_bkbase_version() == BKBaseVersion.V4
            and schedule_config["schedule_period"] == OffsetUnit.DAY
            and schedule_config["count_freq"] != 1
        ):
            raise serializers.ValidationError(gettext("BKBase V4 按天调度仅支持周期为 1 天"))
        return attrs


class RuleAuditSourceTypeCheckReqSerializer(serializers.Serializer):
    """
    Rule Audit Source Type Check Req Serializer
    """

    namespace = serializers.CharField(label=gettext_lazy("Namespace"))
    config_type = serializers.ChoiceField(
        label=gettext_lazy("Rule Audit Config Type"), choices=RuleAuditConfigType.choices
    )
    rt_id = serializers.CharField(
        label=gettext_lazy("Result Table ID"), required=False, allow_null=True, allow_blank=True
    )
    link_table = RuleAuditLinkTableSerializer(label=gettext_lazy("Link Table"), required=False, allow_null=True)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        config_type = attrs["config_type"]
        if config_type != RuleAuditConfigType.LINK_TABLE.value:
            if not attrs.get("rt_id"):
                raise serializers.ValidationError(gettext("Config type: %s need rt_id") % config_type)
        elif not attrs.get("link_table"):
            raise serializers.ValidationError(gettext("Config type: %s need link_table") % config_type)
        return attrs


class RuleAuditSourceTypeCheckRespSerializer(serializers.Serializer):
    support_source_types = serializers.ListField(
        label=gettext_lazy("Support Source Types"),
        child=serializers.ChoiceField(choices=RuleAuditSourceType.choices),
    )


class StrategyRunningStatusListReqSerializer(serializers.Serializer):
    strategy_id = serializers.IntegerField(label=gettext_lazy("Strategy ID"))
    start_time = serializers.DateTimeField(label=gettext_lazy("Start Time"), required=False)
    end_time = serializers.DateTimeField(label=gettext_lazy("End Time"), required=False)
    limit = serializers.IntegerField(label=gettext_lazy("Limit"), default=100)
    offset = serializers.IntegerField(label=gettext_lazy("Offset"), default=0)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if not (attrs.get("start_time") and attrs.get("end_time")):
            end_time = datetime.now()
            start_time = end_time - timedelta(days=STRATEGY_STATUS_DEFAULT_INTERVAL)
            attrs["start_time"] = start_time
            attrs["end_time"] = end_time
        if attrs["end_time"] < attrs["start_time"]:
            raise serializers.ValidationError(gettext("End time must be greater than start time"))
        return attrs


class RunningStatusSerializer(serializers.Serializer):
    schedule_time = serializers.CharField(label=gettext_lazy("调度时间"))
    err_msg = serializers.CharField(label=gettext_lazy("错误信息"), allow_blank=True, allow_null=True)
    status = serializers.CharField(label=gettext_lazy("状态"), allow_blank=True, allow_null=True)
    status_str = serializers.CharField(label=gettext_lazy("状态字符串"), allow_blank=True, allow_null=True)
    risk_count = serializers.IntegerField(label=gettext_lazy("风险数量"))
    data_time = serializers.CharField(label=gettext_lazy("数据时间"))


class StrategyRunningStatusListRespSerializer(serializers.Serializer):
    strategy_running_status = RunningStatusSerializer(many=True)


# ============== 报告相关序列化器 ==============


class RetrieveStrategyRequestSerializer(serializers.Serializer):
    """
    获取策略详情请求序列化器
    """

    strategy_id = serializers.IntegerField(label=gettext_lazy("策略ID"))


class PreviewReportRequestSerializer(serializers.Serializer):
    """
    报告预览请求序列化器
    """

    risk_id = serializers.CharField(label=gettext_lazy("风险ID"))
    report_config = ReportConfigSerializer()


class PreviewReportResponseSerializer(serializers.Serializer):
    """
    报告预览响应序列化器
    """

    task_id = serializers.CharField(label=gettext_lazy("任务ID"))
    status = serializers.CharField(label=gettext_lazy("任务状态"))


class RiskVariableResponseSerializer(serializers.Serializer):
    """
    风险变量响应序列化器
    """

    field = serializers.CharField(label=gettext_lazy("字段名"))
    name = serializers.CharField(label=gettext_lazy("字段显示名"))
    description = serializers.CharField(label=gettext_lazy("字段描述"), allow_blank=True)


class AggregationFunctionResponseSerializer(serializers.Serializer):
    """
    聚合函数响应序列化器
    """

    id = serializers.CharField(label=gettext_lazy("聚合函数标识"))
    name = serializers.CharField(label=gettext_lazy("聚合函数显示名"))
    supported_field_types = serializers.ListField(label=gettext_lazy("支持的字段类型"), child=serializers.CharField())
