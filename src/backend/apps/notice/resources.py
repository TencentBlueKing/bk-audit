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

from bk_resource import api
from blueapps.utils.logger import logger
from blueapps.utils.request_provider import get_request_username
from django.db import transaction
from django.db.models import Case, Q, When
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from apps.audit.resources import AuditMixinResource
from apps.notice.constants import (
    EventType,
    MemberRole,
    MsgType,
    RelateType,
    TemplateChannel,
    TemplateType,
    get_supported_msg_types,
)
from apps.notice.feature import is_external_email_enabled, is_wecom_group_enabled
from apps.notice.models import NoticeConvergenceRule, NoticeGroup, NoticeLogV2
from apps.notice.send_service import (
    mark_notice_failure,
    mark_notice_success,
    send_notice_log,
)
from apps.notice.serializers import (
    CreateNoticeGroupRequestSerializer,
    CreateNoticeGroupResponseSerializer,
    DeleteNoticeGroupRequestSerializer,
    GetMsgTypeResponseSerializer,
    GetNoticeCommonResponseSerializer,
    ListAllNoticeGroupRequestSerializer,
    ListAllNoticeGroupResponseSerializer,
    ListNoticeGroupRequestSerializer,
    ListNoticeGroupResponseSerializer,
    ListNotificationTemplateVariablesRequestSerializer,
    ListPlatformTemplatesRequestSerializer,
    ListReferencedStrategiesRequestSerializer,
    NoticeGroupInfoSerializer,
    NotificationSettingsResponseSerializer,
    NotificationTemplateVariableSerializer,
    PlatformTemplateItemSerializer,
    PreviewPlatformTemplateRequestSerializer,
    PreviewPlatformTemplateResponseSerializer,
    ReferencedStrategyOptionSerializer,
    RestorePlatformTemplateRequestSerializer,
    RetrieveNoticeGroupRequestSerializer,
    RetrieveNoticeGroupResponseSerializer,
    SendNoticeSerializer,
    TestSendPlatformTemplateRequestSerializer,
    TestSendPlatformTemplateResponseSerializer,
    UpdateNoticeGroupRequestSerializer,
    UpdateNoticeGroupResponseSerializer,
    UpdateNotificationSettingsRequestSerializer,
    UpdatePlatformTemplateRequestSerializer,
)
from apps.notice.template_engine import (
    TemplateValidationError,
    build_deadline_context,
    get_sample_context,
    list_platform_templates,
    preview_platform_template,
    restore_platform_template,
    save_platform_template,
)
from apps.notice.utils import (
    get_group_references,
    get_group_references_map,
    get_scene_referenced_strategies,
    is_email_only_group,
    mask_sensitive_data,
    resolve_wecom_bot_key,
    validate_wecom_group_unique,
)
from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.resource_types import ResourceEnum
from apps.permission.handlers.service import PermissionService
from core.utils.data import choices_to_dict
from services.web.scene.constants import ResourceVisibilityType
from services.web.scene.filters import BindingMetadataHelper, SceneScopeFilter


def _ensure_wecom_group_bot_keys(wecom_groups):
    """校验并补齐企业微信群机器人 Key：空 Key 回退到默认官方机器人，仍为空才拒绝。

    与测试发送共用 resolve_wecom_bot_key 的默认凭证解析，保证「可测试即可保存」。
    解析出的机器人 Key 明文写回落库。
    """
    for item in wecom_groups or []:
        if not isinstance(item, dict):
            continue
        bot_key = item.get("bot_key")
        if not bot_key:
            bot_key = resolve_wecom_bot_key("")
        if not bot_key:
            raise ValidationError({"wecom_groups": "企业微信群机器人 Key 不能为空"})
        item["bot_key"] = bot_key


class NoticeMeta(AuditMixinResource, abc.ABC):
    tags = ["Notice"]
    audit_resource_type = ResourceEnum.NOTICE_GROUP

    def _init_audit_event(self, request_data=None, **kwargs):
        """仅通知模块请求数据脱敏，不改动公共 AuditMixinResource 行为。"""
        return super()._init_audit_event(request_data=mask_sensitive_data(request_data), **kwargs)


class GetMsgType(NoticeMeta):
    name = gettext_lazy("消息类型")
    ResponseSerializer = GetMsgTypeResponseSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        local_msg_type = [value for value in get_supported_msg_types() if value != MsgType.WECOM_GROUP.value]
        cc_msg_type = api.bk_cmsi.get_msg_type()["data"]
        result = [
            _msg_type
            for _msg_type in cc_msg_type
            if _msg_type["type"] in local_msg_type and _msg_type.get("is_active", _msg_type.get("enabled", False))
        ]
        if is_wecom_group_enabled():
            result.append(
                {
                    "type": MsgType.WECOM_GROUP.value,
                    "label": str(MsgType.WECOM_GROUP.label),
                    "icon": f"{MsgType.WECOM_GROUP.value}.svg",
                    "is_active": True,
                }
            )
        return result


class ListNoticeGroup(NoticeMeta):
    name = gettext_lazy("通知组列表")
    RequestSerializer = ListNoticeGroupRequestSerializer
    ResponseSerializer = ListNoticeGroupResponseSerializer
    many_response_data = True
    audit_action = ActionEnum.LIST_NOTICE_GROUP

    def perform_request(self, validated_request_data):
        # 场景过滤
        scene_id = validated_request_data.pop("scene_id", None)
        # 获取所有数据
        notice_groups = NoticeGroup.objects.all()
        # 按场景过滤（通过 ResourceBinding），scene_id 为空时返回全部
        if scene_id is not None:
            notice_groups = SceneScopeFilter.filter_queryset(
                queryset=notice_groups,
                scene_id=scene_id,
                resource_type=ResourceVisibilityType.NOTICE_GROUP,
                pk_field="group_id",
            )
        # 筛选
        keyword = validated_request_data.get("keyword")
        if keyword:
            q = Q(group_name__icontains=keyword)
            try:
                q |= Q(group_id=int(keyword))
            except ValueError:
                pass
            notice_groups = notice_groups.filter(q)
        if validated_request_data.get("group_id") is not None:
            notice_groups = notice_groups.filter(group_id=validated_request_data["group_id"])
        if validated_request_data.get("group_name"):
            notice_groups = notice_groups.filter(group_name__icontains=validated_request_data["group_name"])
        if validated_request_data.get("member"):
            notice_groups = notice_groups.filter(group_member__icontains=validated_request_data["member"])
        if validated_request_data.get("notice_config"):
            notice_groups = notice_groups.filter(notice_config__icontains=validated_request_data["notice_config"])
        if validated_request_data.get("updated_by"):
            notice_groups = notice_groups.filter(updated_by=validated_request_data["updated_by"])
        if validated_request_data.get("strategy_id") is not None:
            strategy_id = validated_request_data["strategy_id"]
            notice_groups = notice_groups.filter(group_id__in=self._group_ids_referenced_by_strategy(strategy_id))
        # 排序
        order_field = validated_request_data.get("order_field")
        if order_field:
            if order_field.lstrip("-") == "reference_count":
                # 引用数为计算字段，无法在数据库层排序：先取全量计算引用数，
                # 再按结果用 Case/When 保持有序 QuerySet（保留分页与模型序列化语义）。
                notice_groups = self._order_by_reference_count(notice_groups, descending=order_field.startswith("-"))
            else:
                notice_groups = notice_groups.order_by(order_field)
        # 批量预加载引用信息并挂到实例（ListNoticeGroupResponseSerializer 从实例属性读取），
        # 避免列表序列化时逐个组触发 JSON_CONTAINS 全表扫描的 N+1 查询。
        self.attach_references(list(notice_groups))
        # 保持返回 QuerySet，以便 bk_resource 走模型序列化分支（返回 list 会触发 dict 反校验而报错）
        return notice_groups

    @staticmethod
    def attach_references(groups) -> None:
        """批量回填用户组的引用策略与引用数到实例属性，供序列化器直接读取。

        一次性查询三张引用表的 JSON 字段并在内存归集，避免列表场景每个组各查一次的 N+1。
        """
        if not groups:
            return
        references_map = get_group_references_map([group.group_id for group in groups])
        for group in groups:
            references = references_map.get(group.group_id, [])
            group.references = references
            group.reference_count = len(references)

    @staticmethod
    def _order_by_reference_count(queryset, descending: bool):
        """按引用数排序：引用数为计算字段，需在 Python 层排序后用 Case/When 重建有序 QuerySet。"""
        groups = list(queryset)
        ListNoticeGroup.attach_references(groups)
        groups.sort(key=lambda group: group.reference_count, reverse=descending)
        ordered_ids = [group.group_id for group in groups]
        if not ordered_ids:
            return queryset.none()
        preserved = Case(*[When(group_id=pk, then=pos) for pos, pk in enumerate(ordered_ids)])
        return queryset.filter(group_id__in=ordered_ids).order_by(preserved)

    @staticmethod
    def _group_ids_referenced_by_strategy(strategy_id: int) -> set:
        from services.web.strategy_v2.models import DispatchRule, Strategy, StrategyRule

        group_ids = set()
        for rule in StrategyRule.objects.filter(strategy_id=strategy_id, is_deleted=False).only(
            "processor", "follower"
        ):
            group_ids.update(rule.processor or [])
            group_ids.update(rule.follower or [])
        for rule in DispatchRule.objects.filter(strategy_id=strategy_id, is_deleted=False).only(
            "processor", "follower", "confirmer"
        ):
            group_ids.update(rule.processor or [])
            group_ids.update(rule.follower or [])
            group_ids.update(rule.confirmer or [])
        strategy = Strategy.objects.filter(strategy_id=strategy_id, is_deleted=False).first()
        if strategy:
            group_ids.update(strategy.processor_groups or [])
            group_ids.update(strategy.notice_groups or [])
        return group_ids


class ListAllNoticeGroup(NoticeMeta):
    name = gettext_lazy("通知组列表(all)")
    RequestSerializer = ListAllNoticeGroupRequestSerializer
    ResponseSerializer = ListAllNoticeGroupResponseSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        scene_id = validated_request_data.get("scene_id")
        queryset = NoticeGroup.objects.all()
        # 按场景过滤（通过 ResourceBinding），scene_id 为空时返回全部
        if scene_id is not None:
            queryset = SceneScopeFilter.filter_queryset(
                queryset=queryset,
                scene_id=scene_id,
                resource_type=ResourceVisibilityType.NOTICE_GROUP,
                pk_field="group_id",
            )
        # 人员类字段选组时排除仅含邮箱成员的组（邮箱仅用于通知，如时限升级通知组）
        if validated_request_data.get("exclude_email_only"):
            email_only_ids = [
                group.group_id
                for group in queryset.only("group_id", "group_member")
                if is_email_only_group(group.group_member)
            ]
            if email_only_ids:
                queryset = queryset.exclude(group_id__in=email_only_ids)
        return queryset


class ListReferencedStrategies(NoticeMeta):
    """
    通知组列表「引用策略」筛选的下拉候选。

    返回场景下（或平台全量）至少引用了一个通知组的策略清单（策略 ID + 名称）
    """

    name = gettext_lazy("通知组引用策略候选")
    RequestSerializer = ListReferencedStrategiesRequestSerializer
    ResponseSerializer = ReferencedStrategyOptionSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        return get_scene_referenced_strategies(scene_id=validated_request_data.get("scene_id"))


class RetrieveNoticeGroup(NoticeMeta):
    name = gettext_lazy("通知组详情")
    RequestSerializer = RetrieveNoticeGroupRequestSerializer
    ResponseSerializer = RetrieveNoticeGroupResponseSerializer
    audit_action = ActionEnum.LIST_NOTICE_GROUP

    def perform_request(self, validated_request_data):
        notice_group = get_object_or_404(NoticeGroup, group_id=validated_request_data.pop("group_id"))
        self.add_audit_instance_to_context(instance=notice_group.audit_instance)
        references = get_group_references(notice_group.group_id)
        setattr(notice_group, "reference_count", len(references))
        return notice_group


class CreateNoticeGroup(NoticeMeta):
    name = gettext_lazy("创建通知组")
    RequestSerializer = CreateNoticeGroupRequestSerializer
    ResponseSerializer = CreateNoticeGroupResponseSerializer
    audit_action = ActionEnum.CREATE_NOTICE_GROUP

    @transaction.atomic
    def _create_local(self, validated_request_data):
        # 场景权限校验
        scene_id = validated_request_data.pop("scene_id", None)
        _ensure_wecom_group_bot_keys(validated_request_data.get("wecom_groups"))
        wecom_groups = validated_request_data.get("wecom_groups") or []
        if wecom_groups:
            validate_wecom_group_unique(wecom_groups)
        # 存入数据库
        notice_group = NoticeGroup.objects.create(**validated_request_data)
        # 创建 ResourceBinding 关联（scene_id 必传，序列化器已校验）
        BindingMetadataHelper.create_resource_binding(
            resource_id=str(notice_group.group_id),
            resource_type=ResourceVisibilityType.NOTICE_GROUP,
            scene_id=scene_id,
        )
        return notice_group

    def _grant_creator(self, notice_group):
        # 授权
        username = get_request_username()
        if username:
            resource_instance = ResourceEnum.NOTICE_GROUP.create_instance(notice_group.group_id)
            PermissionService(username=username).grant_creator_action(resource_instance)

    def _compensate_create_failure(self, notice_group):
        with transaction.atomic():
            BindingMetadataHelper.delete_resource_binding(
                resource_id=notice_group.group_id,
                resource_type=ResourceVisibilityType.NOTICE_GROUP,
            )
            notice_group.delete()

    def perform_request(self, validated_request_data):
        notice_group = self._create_local(validated_request_data)
        try:
            self._grant_creator(notice_group)
        except Exception:
            try:
                self._compensate_create_failure(notice_group)
            except Exception as error:  # best-effort compensation should not mask the original auth error
                logger.exception("[CreateNoticeGroup] compensate create failure failed: %s", error)
            raise
        # 响应
        self.add_audit_instance_to_context(instance=notice_group.audit_instance)
        return notice_group


class UpdateNoticeGroup(NoticeMeta):
    name = gettext_lazy("更新通知组")
    RequestSerializer = UpdateNoticeGroupRequestSerializer
    ResponseSerializer = UpdateNoticeGroupResponseSerializer
    audit_action = ActionEnum.EDIT_NOTICE_GROUP_V2

    def perform_request(self, validated_request_data):
        # 获取实例
        notice_group = get_object_or_404(NoticeGroup, group_id=validated_request_data.pop("group_id"))
        notice_group_origin_data = mask_sensitive_data(NoticeGroupInfoSerializer(notice_group).data)
        if "wecom_groups" in validated_request_data:
            existing_bot_keys = {
                item.get("chat_id"): item.get("bot_key")
                for item in (notice_group.wecom_groups or [])
                if isinstance(item, dict) and item.get("chat_id")
            }
            merged_wecom_groups = []
            for item in validated_request_data["wecom_groups"]:
                item = dict(item)
                if not item.get("bot_key"):
                    old_bot_key = existing_bot_keys.get(item.get("chat_id"))
                    if old_bot_key:
                        item["bot_key"] = old_bot_key
                merged_wecom_groups.append(item)
            _ensure_wecom_group_bot_keys(merged_wecom_groups)
            validate_wecom_group_unique(merged_wecom_groups)
            validated_request_data["wecom_groups"] = merged_wecom_groups
        # 更新
        for key, val in validated_request_data.items():
            setattr(notice_group, key, val)
        notice_group.save(update_fields=validated_request_data.keys())
        # 响应
        setattr(notice_group, "instance_origin_data", notice_group_origin_data)
        self.add_audit_instance_to_context(instance=notice_group.audit_instance)
        return notice_group


class DeleteNoticeGroup(NoticeMeta):
    name = gettext_lazy("删除通知组")
    RequestSerializer = DeleteNoticeGroupRequestSerializer
    audit_action = ActionEnum.DELETE_NOTICE_GROUP_V2

    @transaction.atomic
    def perform_request(self, validated_request_data):
        # 获取实例
        notice_group = get_object_or_404(NoticeGroup, group_id=validated_request_data.pop("group_id"))
        if notice_group.is_system:
            raise serializers.ValidationError(gettext("系统组禁止删除"))
        references = get_group_references(notice_group.group_id)
        if references:
            raise serializers.ValidationError(gettext("用户组被策略引用，禁止删除"))
        # 删除
        self.add_audit_instance_to_context(instance=notice_group.audit_instance)

        notice_group.delete()
        BindingMetadataHelper.delete_resource_binding(
            resource_id=notice_group.group_id,
            resource_type=ResourceVisibilityType.NOTICE_GROUP,
        )


class SendNotice(NoticeMeta):
    name = gettext_lazy("发送消息")
    RequestSerializer = SendNoticeSerializer

    def perform_request(self, validated_request_data):
        NoticeLogV2.objects.create(**validated_request_data)


class GetNoticeCommon(NoticeMeta):
    name = gettext_lazy("Get Notice Common")
    ResponseSerializer = GetNoticeCommonResponseSerializer

    def perform_request(self, validated_request_data):
        return {
            # 内置角色可选项：责任人/责任人上级为动态角色（风险生成后按 operators 展开），
            # 场景管理员/场景使用者/系统管理员为固定角色；成员类型为后端结构字段，无需前端选择。
            "member_role": choices_to_dict(MemberRole, val="value", name="label"),
        }


class ListNotificationTemplateVariables(NoticeMeta):
    name = gettext_lazy("查询通知模板变量")
    RequestSerializer = ListNotificationTemplateVariablesRequestSerializer
    ResponseSerializer = NotificationTemplateVariableSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        from apps.notice.template_variables import get_notification_template_variables

        strategy = None
        strategy_id = validated_request_data.get("strategy_id")
        if strategy_id:
            from services.web.strategy_v2.models import Strategy

            strategy = Strategy.objects.filter(strategy_id=strategy_id).first()
            if strategy is None:
                raise ValidationError({"strategy_id": f"策略不存在: {strategy_id}"})
        sample_context = None
        risk_id = validated_request_data.get("risk_id")
        if risk_id:
            from services.web.risk.models import Risk

            if Risk.objects.filter(risk_id=risk_id).exists():
                try:
                    sample_context = get_sample_context(sample_type="risk", risk_id=risk_id)
                except Exception:
                    sample_context = None
                if sample_context is not None:
                    try:
                        sample_context["deadline"] = build_deadline_context(risk_id)
                    except Exception:
                        pass
        return get_notification_template_variables(
            template_type=validated_request_data.get("template_type") or TemplateType.RISK_PROCESS.value,
            strategy=strategy,
            event_fields=validated_request_data.get("event_fields") or [],
            sample_context=sample_context,
        )


class ListPlatformTemplates(NoticeMeta):
    name = gettext_lazy("查询平台通知模板")
    RequestSerializer = ListPlatformTemplatesRequestSerializer
    ResponseSerializer = PlatformTemplateItemSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        try:
            return list_platform_templates(
                template_type=validated_request_data.get("template_type"),
                channel=validated_request_data.get("channel"),
            )
        except TemplateValidationError as error:
            raise ValidationError(error.errors)


class UpdatePlatformTemplate(NoticeMeta):
    name = gettext_lazy("保存平台通知模板")
    RequestSerializer = UpdatePlatformTemplateRequestSerializer
    ResponseSerializer = PlatformTemplateItemSerializer

    def perform_request(self, validated_request_data):
        try:
            return save_platform_template(
                template_type=validated_request_data["template_type"],
                channel=validated_request_data["channel"],
                title=validated_request_data.get("title"),
                body=validated_request_data["body"],
            )
        except TemplateValidationError as error:
            raise ValidationError(error.errors)


class RestorePlatformTemplate(NoticeMeta):
    name = gettext_lazy("恢复平台内置模板")
    RequestSerializer = RestorePlatformTemplateRequestSerializer
    ResponseSerializer = PlatformTemplateItemSerializer

    def perform_request(self, validated_request_data):
        try:
            return restore_platform_template(
                template_type=validated_request_data["template_type"],
                channel=validated_request_data["channel"],
            )
        except TemplateValidationError as error:
            raise ValidationError(error.errors)


def _collect_preview_extra_variables(validated_request_data: dict) -> set:
    """收集预览/测试发送需要额外允许的事件字段（来自策略配置、风险数据或草稿表单字段）。"""
    from apps.notice.template_engine import collect_risk_event_field_names
    from apps.notice.template_variables import (
        build_event_variable_token,
        collect_strategy_event_variables,
    )

    extra_variables = set()
    for field_name in validated_request_data.get("event_fields") or []:
        if isinstance(field_name, str) and field_name.strip():
            extra_variables.add(build_event_variable_token(field_name.strip()))

    requested_strategy_id = validated_request_data.get("strategy_id")
    strategy_id = requested_strategy_id
    risk_id = validated_request_data.get("risk_id")
    if risk_id:
        from services.web.risk.models import Risk

        risk = Risk.objects.filter(risk_id=risk_id).first()
        if risk is not None:
            if not strategy_id:
                strategy_id = getattr(risk, "strategy_id", None)
            for field_name in collect_risk_event_field_names(risk):
                extra_variables.add(build_event_variable_token(field_name))

    if strategy_id:
        from services.web.strategy_v2.models import Strategy

        strategy = Strategy.objects.filter(strategy_id=strategy_id).first()
        if strategy is None:
            if requested_strategy_id:
                raise ValidationError({"strategy_id": f"策略不存在: {strategy_id}"})
        else:
            extra_variables.update(collect_strategy_event_variables(strategy))
    return extra_variables


def _load_preview_strategy(validated_request_data: dict):
    """加载预览/测试发送所关联的策略，用于事件字段类型校验。"""
    from services.web.risk.models import Risk
    from services.web.strategy_v2.models import Strategy

    strategy_id = validated_request_data.get("strategy_id")
    if not strategy_id and validated_request_data.get("risk_id"):
        risk = Risk.objects.filter(risk_id=validated_request_data["risk_id"]).only("strategy_id").first()
        if risk is not None:
            strategy_id = getattr(risk, "strategy_id", None)
    if not strategy_id:
        return None
    return Strategy.objects.filter(strategy_id=strategy_id).first()


class PreviewPlatformTemplate(NoticeMeta):
    name = gettext_lazy("预览平台通知模板")
    RequestSerializer = PreviewPlatformTemplateRequestSerializer
    ResponseSerializer = PreviewPlatformTemplateResponseSerializer

    def perform_request(self, validated_request_data):
        extra_allowed_variables = _collect_preview_extra_variables(validated_request_data)
        strategy = _load_preview_strategy(validated_request_data)
        try:
            return preview_platform_template(
                template_type=validated_request_data["template_type"],
                channel=validated_request_data["channel"],
                title=validated_request_data.get("title"),
                body=validated_request_data.get("body"),
                sample_type=validated_request_data.get("sample_type", "default"),
                risk_id=validated_request_data.get("risk_id"),
                extra_allowed_variables=extra_allowed_variables,
                strategy=strategy,
            )
        except TemplateValidationError as error:
            raise ValidationError(error.errors)


def _serialize_notification_settings():
    rules = list(NoticeConvergenceRule.objects.all().order_by("id"))
    latest = max(rules, key=lambda item: item.updated_at or item.created_at) if rules else None
    updated_at = None
    if latest and latest.updated_at:
        value = latest.updated_at
        if timezone.is_naive(value):
            value = timezone.make_aware(value)
        updated_at = timezone.localtime(value).strftime("%Y-%m-%d %H:%M:%S")
    return {
        "convergence_rules": [
            {
                "id": item.id,
                "name": item.name,
                "event_types": item.event_types,
                "window_minutes": item.window_minutes,
                "enabled": item.enabled,
            }
            for item in rules
        ],
        "updated_by": latest.updated_by if latest else "",
        "updated_at": updated_at,
    }


class GetNotificationSettings(NoticeMeta):
    name = gettext_lazy("查询平台通知设置")
    ResponseSerializer = NotificationSettingsResponseSerializer

    def perform_request(self, validated_request_data):
        return _serialize_notification_settings()


class UpdateNotificationSettings(NoticeMeta):
    name = gettext_lazy("保存平台通知设置")
    RequestSerializer = UpdateNotificationSettingsRequestSerializer
    ResponseSerializer = NotificationSettingsResponseSerializer

    @transaction.atomic
    def perform_request(self, validated_request_data):
        rules_data = validated_request_data.get("convergence_rules", [])
        seen_event_types = set()
        for item in rules_data:
            if not item.get("enabled", True):
                continue
            for event_type in item.get("event_types", []):
                if event_type not in EventType.values:
                    raise ValidationError({"convergence_rules": f"不支持的事件类型: {event_type}"})
                if event_type in seen_event_types:
                    raise ValidationError({"convergence_rules": f"事件类型 {event_type} 冲突"})
                seen_event_types.add(event_type)

        existing = {item.id: item for item in NoticeConvergenceRule.objects.select_for_update().all()}
        kept_ids = set()
        for item in rules_data:
            data = dict(item)
            rule_id = data.pop("id", None)
            if rule_id is not None:
                rule = existing.get(int(rule_id))
                if not rule:
                    raise ValidationError({"convergence_rules": f"规则不存在: {rule_id}"})
                for field, value in data.items():
                    setattr(rule, field, value)
                rule.save()
            else:
                rule = NoticeConvergenceRule.objects.create(**data)
            kept_ids.add(rule.id)
        NoticeConvergenceRule.objects.exclude(id__in=kept_ids).delete()
        return _serialize_notification_settings()


class SendTestPlatformTemplate(NoticeMeta):
    name = gettext_lazy("测试发送平台通知模板")
    RequestSerializer = TestSendPlatformTemplateRequestSerializer
    ResponseSerializer = TestSendPlatformTemplateResponseSerializer

    def perform_request(self, validated_request_data):
        template_type = validated_request_data["template_type"]
        channel = validated_request_data["channel"]
        if channel == MsgType.WECOM_GROUP.value:
            if not is_wecom_group_enabled():
                raise ValidationError({"wecom_groups": "企业微信群通知未启用"})
            wecom_groups = validated_request_data.get("wecom_groups") or []
            receivers = []
            for item in wecom_groups:
                bot_key = resolve_wecom_bot_key(item.get("bot_key"))
                if not bot_key:
                    raise ValidationError({"wecom_groups": "企业微信群机器人 Key 不能为空"})
                receivers.append({"chat_id": str(item["chat_id"]), "bot_key": bot_key})
            receivers_values = [item["chat_id"] for item in receivers]
            preview_channel = TemplateChannel.RTX.value
        else:
            raw_receivers = validated_request_data["receivers"]
            receivers = [str(item["value"]) for item in raw_receivers]
            receivers_values = receivers
            if channel == MsgType.MAIL.value and any("@" in value for value in receivers_values):
                if not is_external_email_enabled():
                    raise ValidationError({"receivers": "外部邮箱通知未启用"})
            if channel != MsgType.MAIL.value and any(item.get("type") == "email" for item in raw_receivers):
                raise ValidationError({"receivers": "外部邮箱仅支持邮件渠道"})
            preview_channel = channel
        risk_id = validated_request_data.get("risk_id") or ""
        sample_type = validated_request_data.get("sample_type") or "default"
        if sample_type == "risk" and not risk_id:
            raise ValidationError({"risk_id": "使用风险样例时必须选择风险"})
        extra_allowed_variables = _collect_preview_extra_variables(validated_request_data)
        strategy = _load_preview_strategy(validated_request_data)
        try:
            rendered = preview_platform_template(
                template_type=template_type,
                channel=preview_channel,
                title=validated_request_data.get("title"),
                body=validated_request_data.get("body"),
                sample_type=sample_type,
                risk_id=risk_id or None,
                extra_allowed_variables=extra_allowed_variables,
                strategy=strategy,
            )
        except TemplateValidationError as error:
            raise ValidationError(error.errors)

        event_type = EventType.RISK_PROCESS.value if template_type == TemplateType.CONVERGENCE.value else template_type
        notice_log = NoticeLogV2.objects.create(
            relate_type=RelateType.RISK.value,
            relate_id=risk_id,
            agg_key=None,
            msg_type=[channel],
            receivers=receivers if channel == MsgType.WECOM_GROUP.value else receivers_values,
            original_receivers=receivers if channel == MsgType.WECOM_GROUP.value else raw_receivers,
            title=rendered["title"],
            content=rendered["body"],
            event_type=event_type,
            converge_status="normal",
            is_test=True,
            dedup_key=None,
        )
        result, title, body = send_notice_log(notice_log)
        if result.success:
            mark_notice_success(notice_log, title, body, result)
            return {"success": True, "message": "测试发送成功", "delivery_id": notice_log.id}
        mark_notice_failure(notice_log, title, body, result)
        return {"success": False, "message": result.error or "测试发送失败", "delivery_id": notice_log.id}
