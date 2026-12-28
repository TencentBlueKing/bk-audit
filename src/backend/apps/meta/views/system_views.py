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
from django.shortcuts import get_object_or_404
from rest_framework.permissions import IsAuthenticated

from apps.meta.constants import SYSTEM_INSTANCE_SEPARATOR
from apps.meta.models import ResourceType
from apps.meta.permissions import (
    SearchLogSystemSearchPermission,
    SystemPermissionHandler,
)
from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.drf import insert_action_permission_field
from core.utils.data import (
    get_request_permission_value,
    validate_request_permission_targets,
)


class SystemsViewSet(ResourceViewSet):
    lookup_field = "system_id"

    def get_permissions(self):
        if self.action in ["retrieve", "resource_types", "resource_type_schema", "actions"]:
            return SystemPermissionHandler.system_view_permissions()
        if self.action == "create":
            return [IsAuthenticated()]
        if self.action in {"update", "audit_status", "favorite"} and not getattr(self, "swagger_fake_view", False):
            validate_request_permission_targets(self.request, system_id=self.kwargs["system_id"])
        if self.action == "update":
            return SystemPermissionHandler.system_edit_permissions()
        if self.action in ["audit_status"]:
            # 审计状态允许任意来源系统更新，但仍需要系统管理员/系统编辑权限。
            return [SystemPermissionHandler.generate_permission([ActionEnum.EDIT_SYSTEM])]
        if self.action in ["search", "resource_type_schema_search"]:
            return [SearchLogSystemSearchPermission()]
        # all,favorite,resource_type_search,action_search,list
        return []

    resource_routes = [
        ResourceRoute("GET", resource.meta.system_list, enable_paginate=True),
        ResourceRoute("GET", resource.meta.system_info, pk_field="system_id"),
        ResourceRoute("GET", resource.meta.action_list, pk_field="system_id", endpoint="actions"),
        ResourceRoute(
            "GET",
            resource.meta.resource_type_list,
            pk_field="system_id",
            endpoint="resource_types",
            decorators=[insert_action_permission_field(actions=[ActionEnum.MANAGE_GLOBAL_SETTING])],
        ),
        ResourceRoute("GET", resource.meta.resource_type_schema, pk_field="system_id", endpoint="resource_type_schema"),
        # 附带权限信息
        ResourceRoute("GET", resource.meta.system_list_all, endpoint="all"),
        # 新增系统操作
        ResourceRoute("POST", resource.meta.create_system),
        ResourceRoute("PUT", resource.meta.update_system, pk_field="system_id"),
        ResourceRoute("PUT", resource.meta.favorite_system, pk_field="system_id", endpoint="favorite"),
        ResourceRoute("PUT", resource.meta.update_system_audit_status, pk_field="system_id", endpoint="audit_status"),
        ResourceRoute("GET", resource.meta.action_search_list, endpoint="action_search"),
        ResourceRoute("GET", resource.meta.resource_type_search_list, endpoint="resource_type_search"),
        # 指定系统搜索
        ResourceRoute("GET", resource.meta.system_info, pk_field="system_id", endpoint="search"),
        ResourceRoute(
            "GET", resource.meta.resource_type_schema, pk_field="system_id", endpoint="resource_type_schema_search"
        ),
    ]


class ActionsViewSet(ResourceViewSet):
    """操作接口"""

    lookup_field = "unique_id"

    def get_system_id_by_unique_id(self) -> str:
        return self.kwargs.get("unique_id", "").split(SYSTEM_INSTANCE_SEPARATOR)[0]

    def get_system_id(self):
        return self.request.data.get("system_id")

    def get_permissions(self):
        if self.action in ["update", "destroy"]:
            return SystemPermissionHandler.system_edit_permissions(get_instance_id=self.get_system_id_by_unique_id)
        if self.action in ["bulk", "create"]:
            return SystemPermissionHandler.system_edit_permissions(get_instance_id=self.get_system_id)

        # action_search
        return []

    resource_routes = [
        ResourceRoute("GET", resource.meta.action_search_list, endpoint="action_search"),
        # 新增操作操作
        ResourceRoute("POST", resource.meta.create_action),
        ResourceRoute("POST", resource.meta.bulk_create_action, endpoint="bulk"),
        ResourceRoute("PUT", resource.meta.update_action, pk_field="unique_id"),
        ResourceRoute("DELETE", resource.meta.delete_action, pk_field="unique_id"),
    ]


class ResourceTypesViewSet(ResourceViewSet):
    lookup_field = "unique_id"

    def get_system_id(self):
        return get_request_permission_value(self.request, "system_id")

    def get_system_id_by_unique_id(self):
        unique_id = self.kwargs["unique_id"]
        system_id = get_object_or_404(ResourceType, unique_id=unique_id).system_id
        if self.action != "retrieve":
            validate_request_permission_targets(self.request, unique_id=unique_id, system_id=system_id)
        return system_id

    def get_permissions(self):
        if self.action == "create":
            return SystemPermissionHandler.system_edit_permissions(self.get_system_id)
        if self.action in {"update", "destroy"}:
            return SystemPermissionHandler.system_edit_permissions(self.get_system_id_by_unique_id)
        if self.action == "retrieve":
            return SystemPermissionHandler.system_view_permissions(self.get_system_id_by_unique_id)
        if self.action in {"list", "tree"}:
            return SystemPermissionHandler.system_view_permissions(self.get_system_id)
        return []

    resource_routes = [
        ResourceRoute("GET", resource.meta.list_resource_type),
        ResourceRoute("GET", resource.meta.get_resource_type_tree, endpoint="tree"),
        ResourceRoute("POST", resource.meta.bulk_create_resource_type, endpoint="bulk_create"),
        ResourceRoute("POST", resource.meta.create_resource_type),
        ResourceRoute("GET", resource.meta.get_resource_type, pk_field='unique_id'),
        ResourceRoute("PUT", resource.meta.update_resource_type, pk_field='unique_id'),
        ResourceRoute("DELETE", resource.meta.delete_resource_type, pk_field='unique_id'),
    ]
