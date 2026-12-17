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
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated

from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.drf import (
    ActionPermission,
    AnyOfPermissions,
    IAMPermission,
    InstanceActionPermission,
    insert_permission_field,
)
from apps.permission.handlers.resource_types import ResourceEnum
from core.utils.data import (
    get_request_permission_value,
    get_value_by_request,
    get_value_by_request_or_path,
    validate_request_permission_targets,
)
from services.web.common.caller_permission import CurrentType
from services.web.risk.models import Risk
from services.web.risk.permissions import RiskViewPermission
from services.web.scene.constants import BindingType, ResourceVisibilityType
from services.web.scene.models import ResourceBinding, ResourceBindingScene
from services.web.strategy_v2.models import Strategy
from services.web.strategy_v2.permissions import get_strategy_binding_type
from services.web.tool.permissions import CallerContextPermission


class StrategyViewSet(ResourceViewSet):
    def get_scene_id(self):
        return get_request_permission_value(self.request, "scene_id")

    def get_strategy_id(self):
        """兼容 path/query/body 中的策略主键读取，优先使用详情路由里的主键值。"""
        return (
            get_value_by_request_or_path(self.request, "strategy_id")
            or get_value_by_request_or_path(self.request, "pk")
            or get_value_by_request(self.request, "related_object_id")
        )

    def get_scene_id_by_strategy(self):
        strategy_id = self.get_strategy_id()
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

    def get_strategy_id_from_body(self):
        """调用方上下文专用的策略主键读取：只认请求体，与资源层同一数据源。"""
        return (getattr(self.request, "data", None) or {}).get("related_object_id")

    def get_scene_id_by_strategy_from_body(self):
        """集合入口专用的场景反查：只认请求体中的策略主键。

        与 get_scene_id_by_strategy 的区别：后者按 path/query/body 依次回退，
        用于详情类路由；集合入口必须与资源层同源，只认 body，
        否则攻击者可在 query 传有权限的策略、body 传目标策略实现越权。
        """
        strategy_id = self.get_strategy_id_from_body()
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

    def get_permissions(self):
        if self.action in ["list"]:
            # 场景视角：请求携带 scene_id 走场景实例权限；平台视角（仅全局策略，无 scene_id）走平台管理权限
            return [
                AnyOfPermissions(
                    IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM]),
                    InstanceActionPermission(
                        actions=[ActionEnum.LIST_STRATEGY],
                        resource_meta=ResourceEnum.SCENE,
                        get_instance_id=self.get_scene_id,
                    ),
                ),
            ]
        if self.action in ["strategy_running_status_list", "retrieve"]:
            # 场景策略：场景实例权限（反查策略所属场景）；全局策略无场景关联，回退平台管理权限
            return [
                AnyOfPermissions(
                    IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM]),
                    InstanceActionPermission(
                        actions=[ActionEnum.LIST_STRATEGY],
                        resource_meta=ResourceEnum.SCENE,
                        get_instance_id=self.get_scene_id_by_strategy,
                    ),
                ),
            ]
        if self.action == "create" and not getattr(self, "swagger_fake_view", False):
            binding_type = get_request_permission_value(self.request, "binding_type")
            scene_id = self.get_scene_id()
            validate_request_permission_targets(self.request, namespace=self.kwargs["namespace"])
            if binding_type == BindingType.PLATFORM_BINDING:
                return [IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM])]
            return [
                AnyOfPermissions(
                    IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM]),
                    InstanceActionPermission(
                        actions=[ActionEnum.CREATE_STRATEGY],
                        resource_meta=ResourceEnum.SCENE,
                        get_instance_id=lambda: scene_id,
                    ),
                )
            ]
        if self.action in {"update", "toggle", "retry", "destroy"} and not getattr(self, "swagger_fake_view", False):
            return self.get_strategy_write_permissions()
        if self.action in ["enum_mapping_by_collection_keys", "enum_mapping_by_collection"]:
            # 集合入口（无 pk_field）：普通权限与下钻权限共用 body 中的 related_object_id，
            # 与资源层 validated_request_data 同源，避免 query/body 分离导致
            # 鉴权对象（按 query 解析）与取数对象（按 body 解析）不同。
            return [
                AnyOfPermissions(
                    CallerContextPermission(CurrentType.STRATEGY.value, self.get_strategy_id_from_body),
                    InstanceActionPermission(
                        actions=[ActionEnum.LIST_STRATEGY],
                        resource_meta=ResourceEnum.SCENE,
                        get_instance_id=self.get_scene_id_by_strategy_from_body,
                    ),
                )
            ]
        return []

    def get_strategy_write_permissions(self):
        strategy_id = self.kwargs[self.lookup_url_kwarg or self.lookup_field]
        namespace = self.kwargs["namespace"]
        strategy = get_object_or_404(Strategy, strategy_id=strategy_id, namespace=namespace)
        binding_type = get_strategy_binding_type(strategy)
        scene_id = (
            ResourceBindingScene.objects.filter(
                scene__is_deleted=False,
                binding__resource_type=ResourceVisibilityType.STRATEGY,
                binding__resource_id=str(strategy_id),
            )
            .values_list("scene_id", flat=True)
            .first()
            if binding_type == BindingType.SCENE_BINDING
            else None
        )
        validate_request_permission_targets(
            self.request, strategy_id=strategy_id, namespace=namespace, binding_type=binding_type, scene_id=scene_id
        )
        if binding_type == BindingType.PLATFORM_BINDING:
            return [IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM])]
        action = ActionEnum.DELETE_STRATEGY if self.action == "destroy" else ActionEnum.EDIT_STRATEGY
        return [InstanceActionPermission(actions=[action], resource_meta=ResourceEnum.STRATEGY)]

    resource_routes = [
        ResourceRoute("GET", resource.strategy_v2.retrieve_strategy, pk_field="strategy_id"),
        ResourceRoute(
            "GET",
            resource.strategy_v2.list_strategy,
            enable_paginate=True,
            decorators=[
                insert_permission_field(
                    actions=[ActionEnum.EDIT_STRATEGY, ActionEnum.DELETE_STRATEGY],
                    id_field=lambda item: item["strategy_id"],
                    data_field=lambda data: data["results"],
                )
            ],
        ),
        ResourceRoute(
            "POST",
            resource.strategy_v2.get_strategy_enum_mapping_by_collection_keys,
            endpoint="enum_mapping_by_collection_keys",
        ),
        ResourceRoute(
            "POST", resource.strategy_v2.get_strategy_enum_mapping_by_collection, endpoint="enum_mapping_by_collection"
        ),
        ResourceRoute("GET", resource.strategy_v2.list_strategy_all, endpoint="all"),
        ResourceRoute("POST", resource.strategy_v2.create_strategy),
        ResourceRoute("PUT", resource.strategy_v2.update_strategy, pk_field="strategy_id"),
        ResourceRoute("DELETE", resource.strategy_v2.delete_strategy, pk_field="strategy_id"),
        ResourceRoute("POST", resource.strategy_v2.toggle_strategy, pk_field="strategy_id", endpoint="toggle"),
        ResourceRoute("GET", resource.strategy_v2.get_strategy_common, endpoint="common"),
        ResourceRoute("GET", resource.strategy_v2.get_strategy_status, endpoint="status"),
        ResourceRoute("PUT", resource.strategy_v2.retry_strategy, pk_field="strategy_id", endpoint="retry"),
        ResourceRoute("GET", resource.strategy_v2.get_strategy_display_info, endpoint="display_info"),
        ResourceRoute(
            "POST", resource.strategy_v2.rule_audit_source_type_check, endpoint="rule_audit_source_type_check"
        ),
        ResourceRoute(
            "GET",
            resource.strategy_v2.strategy_running_status_list,
            pk_field="strategy_id",
            endpoint="strategy_running_status_list",
        ),
    ]


class StrategyTagsViewSet(ResourceViewSet):
    def get_scene_id(self):
        return get_request_permission_value(self.request, "scene_id")

    def get_permissions(self):
        if self.action in ["list"]:
            # 场景视角：请求携带 scene_id 走场景实例权限；平台视角（无 scene_id）走平台管理权限
            return [
                AnyOfPermissions(
                    IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM]),
                    InstanceActionPermission(
                        actions=[ActionEnum.LIST_STRATEGY],
                        resource_meta=ResourceEnum.SCENE,
                        get_instance_id=self.get_scene_id,
                    ),
                )
            ]
        return []

    resource_routes = [
        ResourceRoute("GET", resource.strategy_v2.list_strategy_tags),
    ]


class StrategyFieldsViewSet(ResourceViewSet):
    def get_permissions(self):
        return []

    resource_routes = [
        ResourceRoute("GET", resource.strategy_v2.list_strategy_fields),
        ResourceRoute("GET", resource.strategy_v2.get_strategy_field_value, endpoint="value"),
        ResourceRoute("GET", resource.strategy_v2.get_event_fields_config, endpoint="fields_config"),
    ]


class StrategyTableViewSet(ResourceViewSet):
    # TODO: 需要补充内部数据权限筛选

    def get_scene_id(self):
        return get_request_permission_value(self.request, "scene_id")

    def get_permissions(self):
        if self.action == "rt_last_data":
            if "HTTP_X_ASYNC_TASK" in self.request.META:
                raise ValidationError(gettext("结果表预览仅支持同步请求"))
            if any(
                namespace != self.kwargs["namespace"] for namespace in self.request.query_params.getlist("namespace")
            ):
                raise ValidationError({"namespace": gettext("预览命名空间与 URL 不一致")})
            return [IsAuthenticated()]
        if self.action == "scene_permission_tables" or (
            self.action in ("projects", "project_tables")
            and self.get_scene_id()
            and get_value_by_request(self.request, "table_type") != "MineBizRt"
        ):
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.MANAGE_SCENE],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id,
                )
            ]
        return [
            AnyOfPermissions(
                IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM]),
                ActionPermission(
                    actions=[
                        ActionEnum.CREATE_STRATEGY,
                        ActionEnum.LIST_STRATEGY,
                        ActionEnum.EDIT_STRATEGY,
                        ActionEnum.DELETE_STRATEGY,
                    ]
                ),
            )
        ]

    resource_routes = [
        ResourceRoute("GET", resource.strategy_v2.list_tables),
        ResourceRoute("GET", resource.strategy_v2.list_table_projects, endpoint="projects"),
        ResourceRoute("GET", resource.strategy_v2.list_project_tables, endpoint="project_tables"),
        ResourceRoute("GET", resource.strategy_v2.get_rt_fields, endpoint="rt_fields"),
        ResourceRoute("GET", resource.strategy_v2.get_rt_meta, endpoint="rt_meta"),
        ResourceRoute("GET", resource.strategy_v2.get_rt_last_data, endpoint="rt_last_data"),
        ResourceRoute("GET", resource.strategy_v2.bulk_get_rt_fields, endpoint="bulk_rt_fields"),
        ResourceRoute(
            "GET",
            resource.strategy_v2.get_scene_permission_tables,
            endpoint="scene_permission_tables",
        ),
    ]


class LinkTableViewSet(ResourceViewSet):
    def get_scene_id(self):
        return get_request_permission_value(self.request, "scene_id")

    def get_permissions(self):
        if self.action in ["list", "tags"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.LIST_LINK_TABLE],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id,
                ),
            ]
        if self.action in ["all"]:
            # 场景视角：请求携带 scene_id 走场景实例权限；平台视角（全局策略，无 scene_id）走平台管理权限
            return [
                AnyOfPermissions(
                    IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM]),
                    InstanceActionPermission(
                        actions=[ActionEnum.LIST_LINK_TABLE],
                        resource_meta=ResourceEnum.SCENE,
                        get_instance_id=self.get_scene_id,
                    ),
                ),
            ]
        if self.action in ["create"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.CREATE_LINK_TABLE],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id,
                ),
            ]
        if self.action in {"update", "destroy"}:
            if not getattr(self, "swagger_fake_view", False):
                validate_request_permission_targets(self.request, uid=self.kwargs[self.lookup_field])
            action = ActionEnum.EDIT_LINK_TABLE if self.action == "update" else ActionEnum.DELETE_LINK_TABL
            return [InstanceActionPermission(actions=[action], resource_meta=ResourceEnum.LINK_TABLE)]
        if self.action in ["retrieve"]:
            return [
                InstanceActionPermission(actions=[ActionEnum.VIEW_LINK_TABLE], resource_meta=ResourceEnum.LINK_TABLE)
            ]
        return []

    resource_routes = [
        ResourceRoute(
            "GET",
            resource.strategy_v2.list_link_table,
            enable_paginate=True,
            decorators=[
                insert_permission_field(
                    actions=[ActionEnum.VIEW_LINK_TABLE, ActionEnum.EDIT_LINK_TABLE, ActionEnum.DELETE_LINK_TABL],
                    id_field=lambda item: item["uid"],
                    data_field=lambda data: data["results"],
                )
            ],
        ),
        ResourceRoute("GET", resource.strategy_v2.get_link_table, pk_field="uid"),
        ResourceRoute("GET", resource.strategy_v2.list_link_table_all, endpoint="all"),
        ResourceRoute("POST", resource.strategy_v2.create_link_table),
        ResourceRoute("PUT", resource.strategy_v2.update_link_table, pk_field="uid"),
        ResourceRoute("DELETE", resource.strategy_v2.delete_link_table, pk_field="uid"),
        ResourceRoute("GET", resource.strategy_v2.list_link_table_tags, endpoint="tags"),
    ]


class ReportViewSet(ResourceViewSet):
    """
    风险报告配置相关接口

    提供报告模板配置所需的风险变量和聚合函数列表。
    以及报告预览接口。
    """

    def get_permissions(self):
        """预览需样本可见，且具备源策略编辑或其归属范围的创建权限。"""
        # OpenAPI 只探查权限类型，没有可供鉴权的业务请求。
        if self.action != "preview" or getattr(self, "swagger_fake_view", False):
            return []

        # POST Resource 只读取正文，权限校验必须使用同一个风险，不能被 query 覆盖。
        risk = get_object_or_404(Risk, risk_id=self.request.data.get("risk_id"))
        strategy = get_object_or_404(Strategy, strategy_id=risk.strategy_id, namespace=self.kwargs["namespace"])
        binding = get_object_or_404(
            ResourceBinding, resource_type=ResourceVisibilityType.STRATEGY, resource_id=str(strategy.strategy_id)
        )
        if binding.binding_type == BindingType.PLATFORM_BINDING:
            # 全局策略分配的可见场景不是归属场景，沿用平台创建策略权限。
            create_permission = IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM])
        elif binding.binding_type == BindingType.SCENE_BINDING:
            scene_ids = list(
                ResourceBindingScene.objects.filter(binding=binding, scene__is_deleted=False).values_list(
                    "scene_id", flat=True
                )[:2]
            )
            if len(scene_ids) != 1:
                raise Http404
            create_permission = InstanceActionPermission(
                actions=[ActionEnum.CREATE_STRATEGY],
                resource_meta=ResourceEnum.SCENE,
                get_instance_id=lambda: scene_ids[0],
            )
        else:
            raise Http404

        return [
            RiskViewPermission(
                actions=[ActionEnum.LIST_RISK],
                resource_meta=ResourceEnum.RISK,
                get_instance_id=lambda: risk.risk_id,
            ),
            AnyOfPermissions(
                InstanceActionPermission(
                    actions=[ActionEnum.EDIT_STRATEGY],
                    resource_meta=ResourceEnum.STRATEGY,
                    get_instance_id=lambda: strategy.strategy_id,
                ),
                create_permission,
            ),
        ]

    resource_routes = [
        ResourceRoute("GET", resource.strategy_v2.list_risk_variables, endpoint="risk_variables"),
        ResourceRoute("GET", resource.strategy_v2.list_aggregation_functions, endpoint="aggregation_functions"),
        ResourceRoute("POST", resource.strategy_v2.preview_risk_report, endpoint="preview"),
    ]
