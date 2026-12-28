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

from collections.abc import Mapping
from functools import wraps

from bk_resource import api, resource
from bk_resource.viewsets import ResourceRoute, ResourceViewSet
from django.utils.translation import gettext
from rest_framework.exceptions import ParseError, PermissionDenied
from rest_framework.fields import CharField, empty

from apps.meta.permissions import SystemPermissionHandler
from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.drf import (
    IAMPermission,
    InstancePermission,
    insert_permission_field,
)
from core.exceptions import PermissionException, ValidationError
from services.web.databus.collector.serializers import GetApiPushRequestSerializer
from services.web.databus.models import CollectorConfig


def _get_body_system_id(request):
    data = request.data
    if not isinstance(data, Mapping):
        raise ParseError(gettext("请求体必须为 JSON/Form 对象"))
    system_id = CharField().run_validation(data.get("system_id", empty))
    if any(value.strip() != system_id for value in request.query_params.getlist("system_id")):
        raise ValidationError(message=gettext("请求参数中的系统ID不一致"))
    return system_id


def _mark_collector_etl_save(view):
    """仅在通过权限检查的保存路由上标记请求，不把标记写进任务参数。"""

    @wraps(view)
    def save(self, request, *args, **kwargs):
        request._collector_etl_user_save = request.user.is_authenticated
        return view(self, request, *args, **kwargs)

    return save


class BKLogCollectorPermission(InstancePermission):
    def __init__(self, actions, get_instance_id):
        super().__init__(get_instance_id=get_instance_id)
        self.actions = actions

    def has_permission(self, request, view):
        collector_id = str(self._get_instance_id(request, view))
        action_ids = [action.id for action in self.actions]
        permissions = resource.permission.batch_is_allowed(action_ids=action_ids, resources=[collector_id])
        allowed = permissions.get(collector_id, {})
        for action in self.actions:
            if allowed.get(action.id) is not True:
                apply_data = resource.permission.get_apply_data(action_ids=",".join(action_ids), resources=collector_id)
                raise PermissionException(action_name=action.name, **apply_data)
        return True


class CollectorsViewSet(ResourceViewSet):
    def get_permissions(self):
        if self.action in [
            "etl_preview",
            "batch_subscription_status",
            "bulk_system_collectors_status",
            "pre_check",
            "validate_container_config_yaml",
            "get_bcs_yaml_template",
        ]:
            return []
        if self.action in ["create", "bcs_collector"]:
            return [
                SystemPermissionHandler.generate_permission(
                    [ActionEnum.EDIT_SYSTEM], get_instance_id=self.get_create_system_id
                )
            ]
        if self.action in ["api_push", "create_api_push", "api_push_tail_log"]:
            return [
                SystemPermissionHandler.generate_permission(
                    [ActionEnum.EDIT_SYSTEM], get_instance_id=self.get_api_push_system_id
                )
            ]
        if self.action == "join_data":
            return [IAMPermission(actions=[ActionEnum.MANAGE_GLOBAL_SETTING])]
        if self.action == "retrieve":
            return [
                *SystemPermissionHandler.system_view_permissions(get_instance_id=self.get_collector_system_id),
                BKLogCollectorPermission(
                    actions=[ActionEnum.VIEW_COLLECTION_BK_LOG],
                    get_instance_id=self.get_collector_config_id,
                ),
            ]

        if self.action in ["update", "destroy", "update_bcs_collector", "collector_etl", "retry_task"]:
            return [
                SystemPermissionHandler.generate_permission(
                    [ActionEnum.EDIT_SYSTEM], get_instance_id=self.get_collector_system_id
                ),
                BKLogCollectorPermission(
                    actions=[
                        ActionEnum.VIEW_COLLECTION_BK_LOG,
                        ActionEnum.MANAGE_COLLECTION_BK_LOG,
                    ],
                    get_instance_id=self.get_collector_config_id,
                ),
            ]
        if self.action == "metadata":
            get_system_id = self.get_collector_system_id if "pk" in self.kwargs else self.get_query_system_id
            return SystemPermissionHandler.system_view_permissions(get_instance_id=get_system_id)
        if self.action in ["list", "system_collectors_status", "api_push_host", "snapshot_status"]:
            return SystemPermissionHandler.system_view_permissions(get_instance_id=self.get_query_system_id)
        if self.action in ["task_status", "tail_log", "task_detail", "subscription_status", "etl_field_history"]:
            return SystemPermissionHandler.system_view_permissions(get_instance_id=self.get_collector_system_id)
        raise PermissionDenied()

    def get_collector_config_id(self):
        return self.kwargs["pk"]

    def get_collector_system_id(self):
        collector = resource.databus.collector.get_collector(collector_config_id=self.get_collector_config_id())
        return collector["system_id"]

    def get_create_system_id(self):
        return _get_body_system_id(self.request)

    def get_query_system_id(self):
        return CharField().run_validation(self.request.query_params.get("system_id", empty))

    def get_api_push_system_id(self):
        # 与 ResourceRoute 读取同一份输入；采集项只按已鉴权的系统查本地绑定。
        data = self.request.data if self.action == "create_api_push" else self.request.query_params
        serializer = GetApiPushRequestSerializer(data=data)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data["system_id"]

    resource_routes = [
        ResourceRoute(
            "GET",
            resource.databus.collector.get_collectors,
            decorators=[
                insert_permission_field(
                    actions=[ActionEnum.VIEW_COLLECTION_BK_LOG, ActionEnum.MANAGE_COLLECTION_BK_LOG],
                    id_field=lambda item: item["collector_config_id"],
                )
            ],
        ),
        ResourceRoute("GET", resource.databus.collector.get_collector_info, pk_field="collector_config_id"),
        ResourceRoute("PUT", resource.databus.collector.update_collector, pk_field="collector_config_id"),
        ResourceRoute("DELETE", resource.databus.collector.delete_collector, pk_field="collector_config_id"),
        ResourceRoute("POST", resource.databus.collector.create_collector),
        ResourceRoute(
            "POST",
            resource.databus.collector.collector_etl,
            endpoint="collector_etl",
            pk_field="collector_config_id",
            decorators=[_mark_collector_etl_save],
        ),
        ResourceRoute(
            "GET", api.bk_log.get_subscript_task_status, endpoint="task_status", pk_field="collector_config_id"
        ),
        ResourceRoute("GET", api.bk_log.get_collector_tail_log, endpoint="tail_log", pk_field="collector_config_id"),
        ResourceRoute(
            "GET",
            resource.databus.collector.system_collectors_status,
            endpoint="system_collectors_status",
        ),
        ResourceRoute(
            "POST",
            resource.databus.collector.bulk_system_collectors_status,
            endpoint="bulk_system_collectors_status",
        ),
        ResourceRoute(
            "GET", api.bk_log.get_subscript_task_detail, endpoint="task_detail", pk_field="collector_config_id"
        ),
        ResourceRoute("POST", api.bk_log.retry_subscript_task, endpoint="retry_task", pk_field="collector_config_id"),
        ResourceRoute(
            "GET", api.bk_log.get_subscription_status, pk_field="collector_config_id", endpoint="subscription_status"
        ),
        ResourceRoute("POST", resource.databus.collector.etl_preview, endpoint="etl_preview"),
        ResourceRoute("GET", api.bk_log.batch_subscription_status, endpoint="batch_subscription_status"),
        ResourceRoute("PUT", resource.databus.collector.toggle_join_data, endpoint="join_data"),
        ResourceRoute(
            "GET",
            resource.databus.collector.etl_field_history,
            endpoint="etl_field_history",
            pk_field="collector_config_id",
        ),
        ResourceRoute("GET", api.bk_log.pre_check_collector_en_name, endpoint="pre_check"),
        ResourceRoute("POST", api.bk_log.validate_container_config_yaml, endpoint="validate_container_config_yaml"),
        ResourceRoute("GET", resource.databus.collector.get_bcs_yaml_template, endpoint="get_bcs_yaml_template"),
        ResourceRoute("POST", resource.databus.collector.create_bcs_collector, endpoint="bcs_collector"),
        ResourceRoute(
            "PUT",
            resource.databus.collector.update_bcs_collector,
            endpoint="update_bcs_collector",
            pk_field="collector_config_id",
        ),
        ResourceRoute("GET", resource.databus.collector.get_api_push, endpoint="api_push"),
        ResourceRoute("POST", resource.databus.collector.create_api_push, endpoint="create_api_push"),
        ResourceRoute("GET", resource.databus.collector.api_push_host, endpoint="api_push_host"),
        ResourceRoute("GET", resource.databus.collector.api_push_tail_log, endpoint="api_push_tail_log"),
        ResourceRoute("GET", resource.databus.collector.snapshot_status, endpoint="snapshot_status"),
    ]


class DataIdBase:
    def get_system_id(self):
        # step 1: 根据bk_data_id转换成实际的system_id
        bk_data_id = self.kwargs.get("pk")
        if not bk_data_id:
            bk_data_id = self.request.query_params.get("bk_data_id") or self.request.data.get("bk_data_id")
        if bk_data_id:
            try:
                return CollectorConfig.objects.get(bk_data_id=bk_data_id).system_id
            except CollectorConfig.DoesNotExist:
                pass
        # step 2: 直接从数据中获取 system_id
        system_id = self.request.query_params.get("system_id") or self.request.data.get("system_id")
        if system_id:
            return system_id
        raise ValidationError(message=gettext("无法获取系统ID"))


class DataIdsViewSet(DataIdBase, ResourceViewSet):
    def get_list_system_id(self):
        # 列表查询仅使用 query_params 中的 system_id，避免借用有权限的 bk_data_id 跨系统越权读取。
        system_id = (self.request.query_params.get("system_id") or "").strip()
        if system_id:
            return system_id
        raise ValidationError(message=gettext("无法获取系统ID"))

    def get_permissions(self):
        if self.action in ["list"]:
            return SystemPermissionHandler.system_view_permissions(get_instance_id=self.get_list_system_id)
        if self.action == "apply_source":
            # 路由层在异步投递前检查，Resource 层覆盖直接调用。
            return [
                SystemPermissionHandler.generate_permission(
                    [ActionEnum.EDIT_SYSTEM], get_instance_id=lambda: _get_body_system_id(self.request)
                )
            ]
        if self.action in ["tail", "destroy"]:
            return [
                SystemPermissionHandler.generate_permission(
                    [ActionEnum.EDIT_SYSTEM], get_instance_id=self.get_system_id
                )
            ]
        return []

    resource_routes = [
        ResourceRoute("POST", resource.databus.collector.apply_data_id_source, endpoint="apply_source"),
        ResourceRoute("GET", resource.databus.collector.get_system_data_id_list),
        ResourceRoute("GET", resource.databus.collector.get_my_data_id_list, endpoint="mine"),
        ResourceRoute("GET", resource.databus.collector.get_data_id_detail, pk_field="bk_data_id"),
        ResourceRoute("GET", resource.databus.collector.get_data_id_tail, pk_field="bk_data_id", endpoint="tail"),
        ResourceRoute("DELETE", resource.databus.collector.delete_data_id, pk_field="bk_data_id"),
    ]


class DataIdEtlViewSet(DataIdBase, ResourceViewSet):
    def get_permissions(self):
        if self.action in ["create", "field_history"]:
            return [
                SystemPermissionHandler.generate_permission(
                    [ActionEnum.EDIT_SYSTEM], get_instance_id=self.get_system_id
                )
            ]
        return []

    resource_routes = [
        ResourceRoute("POST", resource.databus.collector.data_id_etl_storage, decorators=[_mark_collector_etl_save]),
        ResourceRoute("POST", resource.databus.collector.data_id_etl_preview, endpoint="preview"),
        ResourceRoute(
            "GET", resource.databus.collector.data_id_etl_field_history, pk_field="bk_data_id", endpoint="field_history"
        ),
    ]
