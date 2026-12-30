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

from bk_resource import resource
from bk_resource.viewsets import ResourceRoute, ResourceViewSet
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.notice.constants import TemplateType
from apps.notice.serializers import (
    ListPlatformTemplatesRequestSerializer,
    NotificationSettingsResponseSerializer,
    NotificationTemplateVariableSerializer,
    PlatformTemplateItemSerializer,
    PreviewPlatformTemplateBodySerializer,
    PreviewPlatformTemplateResponseSerializer,
    TestSendPlatformTemplateBodySerializer,
    TestSendPlatformTemplateResponseSerializer,
    UpdateNotificationSettingsRequestSerializer,
    UpdatePlatformTemplateBodySerializer,
)
from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.drf import (
    AnyOfPermissions,
    IAMPermission,
    InstanceActionPermission,
    insert_permission_field,
)
from apps.permission.handlers.resource_types import ResourceEnum
from core.utils.data import (
    get_request_permission_value,
    get_value_by_request_or_path,
    validate_request_permission_targets,
)
from services.web.scene.constants import ResourceVisibilityType
from services.web.scene.models import ResourceBindingScene


class NoticeViewSet(ResourceViewSet):
    """
    Notice Endpoint
    """

    resource_routes = [
        ResourceRoute("GET", resource.notice.get_msg_type, endpoint="msg_type"),
        ResourceRoute("GET", resource.notice.get_notice_common, endpoint="common"),
    ]


class NoticeGroupsViewSet(ResourceViewSet):
    """
    Notice Group
    """

    def get_scene_id(self):
        return get_request_permission_value(self.request, "scene_id")

    def get_scene_id_by_notice_group(self):
        group_id = get_value_by_request_or_path(self.request, "group_id") or get_value_by_request_or_path(
            self.request, "pk"
        )
        if not group_id:
            return None
        return (
            ResourceBindingScene.objects.filter(
                scene__is_deleted=False,
                binding__resource_type=ResourceVisibilityType.NOTICE_GROUP,
                binding__resource_id=str(group_id),
            )
            .values_list("scene_id", flat=True)
            .first()
        )

    def get_permissions(self):
        if self.action in ["list", "all", "referenced_strategies"]:
            scene_id = get_request_permission_value(self.request, "scene_id")
            if scene_id:
                return [
                    InstanceActionPermission(
                        actions=[ActionEnum.LIST_NOTICE_GROUP],
                        resource_meta=ResourceEnum.SCENE,
                        get_instance_id=self.get_scene_id,
                    ),
                ]
            else:
                # 不传 scene_id 时，需要平台管理员权限
                return [IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM])]
        if self.action in ["retrieve"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.LIST_NOTICE_GROUP],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id_by_notice_group,
                )
            ]
        if self.action in ["create"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.CREATE_NOTICE_GROUP],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id,
                ),
            ]
        if self.action in {"update", "destroy"} and not getattr(self, "swagger_fake_view", False):
            validate_request_permission_targets(self.request, group_id=self.kwargs["pk"])
            if "scene_id" in self.request.data or "scene_id" in self.request.query_params:
                validate_request_permission_targets(self.request, scene_id=self.get_scene_id_by_notice_group())
        if self.action == "update":
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.EDIT_NOTICE_GROUP_V2],
                    resource_meta=ResourceEnum.NOTICE_GROUP,
                    lookup_field="pk",
                )
            ]
        if self.action in ["destroy"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.DELETE_NOTICE_GROUP_V2],
                    resource_meta=ResourceEnum.NOTICE_GROUP,
                    lookup_field="pk",
                )
            ]
        return []

    resource_routes = [
        ResourceRoute(
            "GET",
            resource.notice.list_notice_group,
            enable_paginate=True,
            decorators=[
                insert_permission_field(
                    actions=[ActionEnum.EDIT_NOTICE_GROUP_V2, ActionEnum.DELETE_NOTICE_GROUP_V2],
                    id_field=lambda item: item["group_id"],
                    data_field=lambda data: data["results"],
                )
            ],
        ),
        ResourceRoute("GET", resource.notice.list_all_notice_group, endpoint="all"),
        ResourceRoute("GET", resource.notice.list_referenced_strategies, endpoint="referenced_strategies"),
        ResourceRoute("GET", resource.notice.retrieve_notice_group, pk_field="group_id"),
        ResourceRoute("POST", resource.notice.create_notice_group),
        ResourceRoute("PUT", resource.notice.update_notice_group, pk_field="group_id"),
        ResourceRoute("DELETE", resource.notice.delete_notice_group, pk_field="group_id"),
    ]


# ==================== 平台通知设置与模板 ====================


def get_strategy_scene_id(strategy_id):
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


def get_strategy_related_permissions(strategy_id=None, scene_id=None, write=False, scene_action=None):
    """平台管理员放行；已保存策略按策略/场景权限，新建草稿按场景创建权限。"""
    if strategy_id:
        if write:
            return [
                AnyOfPermissions(
                    IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM]),
                    InstanceActionPermission(
                        actions=[ActionEnum.EDIT_STRATEGY],
                        resource_meta=ResourceEnum.STRATEGY,
                        get_instance_id=lambda: strategy_id,
                    ),
                )
            ]
        return [
            AnyOfPermissions(
                IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM]),
                InstanceActionPermission(
                    actions=[ActionEnum.LIST_STRATEGY],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=lambda: get_strategy_scene_id(strategy_id),
                ),
            )
        ]
    if scene_id:
        return [
            AnyOfPermissions(
                IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM]),
                InstanceActionPermission(
                    actions=[scene_action or ActionEnum.CREATE_STRATEGY],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=lambda: scene_id,
                ),
            )
        ]
    return [IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM])]


def get_template_risk_permissions(data, risk=None):
    """带 risk_id 的预览/测试发送：校验风险可见性，并校验风险属于当前策略或场景。"""
    risk_id = data.get("risk_id")
    if not risk_id:
        return []
    from rest_framework.exceptions import PermissionDenied
    from rest_framework.permissions import BasePermission

    from services.web.risk.permissions import RiskViewPermission

    class RiskSampleScopePermission(BasePermission):
        def has_permission(self, request, view):
            if risk is None:
                raise PermissionDenied("风险样例不存在")
            strategy_id = data.get("strategy_id")
            scene_id = data.get("scene_id")
            if strategy_id:
                if str(risk.strategy_id) != str(strategy_id):
                    raise PermissionDenied("风险样例不属于当前策略")
                return True
            if scene_id and str(risk.scene_id) != str(scene_id):
                raise PermissionDenied("风险样例不属于当前场景")
            return True

    return [
        RiskSampleScopePermission(),
        RiskViewPermission(
            actions=[ActionEnum.LIST_RISK],
            resource_meta=ResourceEnum.RISK,
            get_instance_id=lambda: risk_id,
        ),
    ]


def _normalize_template_params(data):
    """规范化模板示例参数，确保权限判断与资源取数使用同一份风险 ID。"""
    normalized = dict(data or {})
    risk_id = str(normalized.get("risk_id") or "").strip()
    if risk_id:
        normalized["risk_id"] = risk_id
    else:
        normalized.pop("risk_id", None)
    return normalized


def get_template_permissions(data, write=False, risk=None):
    """解析模板预览/测试发送上下文；仅带 risk_id 时按风险固化的策略/场景反查权限。"""
    data = _normalize_template_params(data)
    risk_id = data.get("risk_id")
    if risk_id and risk is None:
        from services.web.risk.models import Risk

        risk = Risk.objects.filter(risk_id=risk_id).first()

    strategy_id = data.get("strategy_id")
    scene_id = data.get("scene_id")
    scene_action = None
    if risk is not None and not strategy_id and not scene_id:
        if write and risk.strategy_id:
            strategy_id = risk.strategy_id
        elif risk.scene_id is not None:
            scene_id = risk.scene_id
            scene_action = ActionEnum.CREATE_STRATEGY if write else ActionEnum.LIST_STRATEGY
        elif risk.strategy_id:
            strategy_id = risk.strategy_id

    permissions = get_strategy_related_permissions(
        strategy_id=strategy_id,
        scene_id=scene_id,
        write=write,
        scene_action=scene_action,
    )
    permissions.extend(get_template_risk_permissions(data, risk=risk))
    return permissions


class PlatformNotificationBaseView(APIView):
    def get_permissions(self):
        return [IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM])]


class PlatformNotificationSettingsView(PlatformNotificationBaseView):
    @extend_schema(responses=NotificationSettingsResponseSerializer)
    def get(self, request):
        return Response(resource.notice.get_notification_settings.request({}, _request=request))

    @extend_schema(
        request=UpdateNotificationSettingsRequestSerializer,
        responses=NotificationSettingsResponseSerializer,
    )
    def put(self, request):
        return Response(resource.notice.update_notification_settings.request(request.data, _request=request))


class PlatformNotificationTemplateVariablesView(APIView):
    def _resolve_request_params(self):
        """统一解析并缓存当前请求参数与风险实例，供权限校验和取数共用。"""
        if hasattr(self, "_resolved_template_params"):
            return self._resolved_template_params
        data = _normalize_template_params(
            {
                key: self.request.query_params.get(key)
                for key in ("template_type", "strategy_id", "scene_id", "risk_id")
                if key in self.request.query_params
            }
        )
        risk = None
        risk_id = data.get("risk_id")
        if risk_id:
            from services.web.risk.models import Risk

            risk = Risk.objects.filter(risk_id=risk_id).first()
        if risk is None:
            data.pop("risk_id", None)
        self._resolved_template_params = data
        self._resolved_template_risk = risk
        return data

    def get_permissions(self):
        data = self._resolve_request_params()
        return get_template_permissions(data, write=False, risk=self._resolved_template_risk)

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name="template_type",
                type=str,
                location=OpenApiParameter.QUERY,
                enum=list(TemplateType.values),
                required=False,
                description="模板类型，默认 risk_process",
            ),
            OpenApiParameter(
                name="strategy_id",
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description="已保存策略 ID，用于补充策略事件字段",
            ),
            OpenApiParameter(
                name="scene_id",
                type=int,
                location=OpenApiParameter.QUERY,
                required=False,
                description="新建策略未保存时用于校验场景权限",
            ),
            OpenApiParameter(
                name="risk_id",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description="真实风险 ID，用于生成变量示例值",
            ),
            OpenApiParameter(
                name="event_fields",
                type=str,
                location=OpenApiParameter.QUERY,
                required=False,
                description="未保存草稿的事件字段名，支持逗号分隔",
            ),
        ],
        responses=NotificationTemplateVariableSerializer(many=True),
    )
    def get(self, request):
        data = dict(self._resolve_request_params())
        data.pop("scene_id", None)
        event_fields = []
        for raw in request.query_params.getlist("event_fields"):
            event_fields.extend(item.strip() for item in raw.split(",") if item.strip())
        if event_fields:
            data["event_fields"] = event_fields
        return Response(resource.notice.list_notification_template_variables.request(data, _request=request))


class PlatformNotificationTemplatesView(PlatformNotificationBaseView):
    @extend_schema(
        parameters=[ListPlatformTemplatesRequestSerializer],
        responses=PlatformTemplateItemSerializer(many=True),
    )
    def get(self, request):
        data = request.query_params.dict()
        return Response(resource.notice.list_platform_templates.request(data, _request=request))


class PlatformNotificationTemplateDetailView(PlatformNotificationBaseView):
    @extend_schema(
        request=UpdatePlatformTemplateBodySerializer,
        responses=PlatformTemplateItemSerializer,
    )
    def patch(self, request, template_type, channel):
        data = dict(request.data)
        data.update({"template_type": template_type, "channel": channel})
        return Response(resource.notice.update_platform_template.request(data, _request=request))

    @extend_schema(responses={200: PlatformTemplateItemSerializer})
    def delete(self, request, template_type, channel):
        data = {"template_type": template_type, "channel": channel}
        return Response(resource.notice.restore_platform_template.request(data, _request=request))


class PlatformNotificationTemplatePreviewView(PlatformNotificationBaseView):
    def get_permissions(self):
        if self.request.method == "POST":
            data = getattr(self.request, "data", {}) or {}
            return get_template_permissions(data, write=False)
        return super().get_permissions()

    @extend_schema(
        request=PreviewPlatformTemplateBodySerializer,
        responses=PreviewPlatformTemplateResponseSerializer,
    )
    def post(self, request, template_type, channel):
        data = dict(request.data)
        data.update({"template_type": template_type, "channel": channel})
        return Response(resource.notice.preview_platform_template.request(data, _request=request))


class PlatformNotificationTemplateTestSendView(PlatformNotificationBaseView):
    def get_permissions(self):
        if self.request.method == "POST":
            data = getattr(self.request, "data", {}) or {}
            return get_template_permissions(data, write=True)
        return super().get_permissions()

    @extend_schema(
        request=TestSendPlatformTemplateBodySerializer,
        responses=TestSendPlatformTemplateResponseSerializer,
    )
    def post(self, request, template_type, channel):
        data = dict(request.data)
        data.update({"template_type": template_type, "channel": channel})
        return Response(resource.notice.send_test_platform_template.request(data, _request=request))
