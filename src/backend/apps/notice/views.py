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
from drf_spectacular.utils import extend_schema
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.notice.serializers import (
    ListPlatformTemplatesRequestSerializer,
    NotificationSettingsResponseSerializer,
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
        if self.action in ["list", "all"]:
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
        ResourceRoute("GET", resource.notice.retrieve_notice_group, pk_field="group_id"),
        ResourceRoute("POST", resource.notice.create_notice_group),
        ResourceRoute("PUT", resource.notice.update_notice_group, pk_field="group_id"),
        ResourceRoute("DELETE", resource.notice.delete_notice_group, pk_field="group_id"),
    ]


# ==================== 平台通知设置与模板 ====================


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
    @extend_schema(
        request=PreviewPlatformTemplateBodySerializer,
        responses=PreviewPlatformTemplateResponseSerializer,
    )
    def post(self, request, template_type, channel):
        data = dict(request.data)
        data.update({"template_type": template_type, "channel": channel})
        return Response(resource.notice.preview_platform_template.request(data, _request=request))


class PlatformNotificationTemplateTestSendView(PlatformNotificationBaseView):
    @extend_schema(
        request=TestSendPlatformTemplateBodySerializer,
        responses=TestSendPlatformTemplateResponseSerializer,
    )
    def post(self, request, template_type, channel):
        data = dict(request.data)
        data.update({"template_type": template_type, "channel": channel})
        return Response(resource.notice.send_test_platform_template.request(data, _request=request))
