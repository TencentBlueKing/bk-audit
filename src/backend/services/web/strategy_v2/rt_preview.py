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

import re

from bk_resource.exceptions import APIRequestError
from django.conf import settings
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy
from rest_framework.exceptions import PermissionDenied, ValidationError

from api.bk_base.constants import UserAuthActionEnum
from apps.exceptions import MetaConfigNotExistException
from apps.meta.constants import SystemAuditStatusEnum
from apps.meta.models import System
from apps.meta.permissions import SearchLogPermission
from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.resource_types import ResourceEnum
from apps.permission.handlers.service import PermissionService
from services.web.bkbase import permissions as bkbase_permissions
from services.web.bkbase.common import get_bkbase_version
from services.web.bkbase.constants import BKBaseVersion
from services.web.bkbase.exceptions import BKBaseException
from services.web.common.constants import ScopeType
from services.web.databus.models import CollectorPlugin
from services.web.scene.constants import (
    BindingType,
    ResourceVisibilityType,
    SceneStatus,
)
from services.web.scene.data_filter import SceneDataFilter
from services.web.scene.models import ResourceBinding, Scene
from services.web.strategy_v2.constants import LinkTableTableType, StrategyStatusChoices
from services.web.strategy_v2.models import LinkTable, Strategy


class RTPreviewPermission:
    def __init__(self, request, data):
        self.request = request
        self.data = data
        self.namespace = data["namespace"]
        self.table_id = data["table_id"]
        self.scene_id = data.get("scene_id")
        self.platform = data["binding_type"] == BindingType.PLATFORM_BINDING
        self.permission = PermissionService(request=request)

    def authorize(self):
        """检查调用入口和数据范围，返回日志样例必须使用的系统过滤条件。"""
        user = getattr(self.request, "user", None)
        if not getattr(user, "is_authenticated", False) or not getattr(user, "username", None):
            raise PermissionDenied()
        table_type, system_ids = self._authorize_context()
        if table_type == LinkTableTableType.EVENT_LOG:
            return self._authorize_log(system_ids)
        # 采集插件的 RT 使用固定名称，也可能有记录在插件上的逻辑表 ID。
        if (
            re.match(r"^[0-9]+_bklog_", self.table_id, re.IGNORECASE)
            or CollectorPlugin.objects.filter(bkbase_table_id=self.table_id).exists()
        ):
            raise PermissionDenied(gettext_lazy("Select the operation log data source to preview this table"))
        try:
            if self.platform:
                self._authorize_project_table()
            elif self.table_id not in SceneDataFilter.get_table_ids(self.scene_id):
                if table_type != LinkTableTableType.MINE_BIZ_RT:
                    raise PermissionDenied(gettext_lazy("The table is outside the authorized scene"))
                self._authorize_personal_table(user.username)
        except (APIRequestError, BKBaseException, KeyError, TypeError) as error:
            raise PermissionDenied(gettext_lazy("Unable to verify result table query permission")) from error
        return ()

    def _require(self, action, resource=None):
        resources = [resource] if resource is not None else []
        if not self.permission.is_allowed(action=action, resources=resources, raise_exception=True):
            raise PermissionDenied()

    def _authorize_context(self):
        if self.data["preview_context"] == "strategy":
            strategy_id = self.data.get("strategy_id")
            if strategy_id:
                strategy = get_object_or_404(Strategy, namespace=self.namespace, strategy_id=strategy_id)
                self._require_binding(
                    ResourceVisibilityType.STRATEGY,
                    strategy_id,
                    legacy_platform_draft=strategy.status == StrategyStatusChoices.DRAFT,
                )
            if self.platform:
                self._require(ActionEnum.MANAGE_PLATFORM)
            elif strategy_id:
                self._require(ActionEnum.EDIT_STRATEGY, ResourceEnum.STRATEGY.create_instance(strategy_id))
            else:
                self._require_scene(ActionEnum.CREATE_STRATEGY)
            if self.data.get("link_table_version"):
                return self._linked_source()
        elif self.data.get("link_table_uid"):
            uid = self.data["link_table_uid"]
            if not LinkTable.objects.filter(namespace=self.namespace, uid=uid).exists():
                raise Http404()
            self._require_binding(ResourceVisibilityType.LINK_TABLE, uid)
            self._require(ActionEnum.EDIT_LINK_TABLE, ResourceEnum.LINK_TABLE.create_instance(str(uid)))
        else:
            self._require_scene(ActionEnum.CREATE_LINK_TABLE)
        return self.data["table_type"], self.data["system_ids"]

    def _require_scene(self, action):
        if not self.scene_id:
            raise ValidationError({"scene_id": gettext_lazy("A scene is required for this preview")})
        get_object_or_404(Scene, scene_id=self.scene_id, status=SceneStatus.ENABLED)
        self._require(action, ResourceEnum.SCENE.create_instance(self.scene_id))

    def _require_binding(self, resource_type, resource_id, *, legacy_platform_draft=False):
        binding = ResourceBinding.objects.filter(resource_type=resource_type, resource_id=str(resource_id)).first()
        if self.platform and (
            (binding and binding.binding_type == BindingType.PLATFORM_BINDING)
            or (binding is None and legacy_platform_draft)
        ):
            return
        if self.platform or binding is None or binding.binding_type != BindingType.SCENE_BINDING:
            raise PermissionDenied(gettext_lazy("The preview context does not match the resource binding"))
        scene_ids = list(
            binding.binding_scenes.filter(scene__is_deleted=False, scene__status=SceneStatus.ENABLED).values_list(
                "scene_id", flat=True
            )[:2]
        )
        if len(scene_ids) != 1 or (self.scene_id is not None and self.scene_id != scene_ids[0]):
            raise PermissionDenied(gettext_lazy("The preview context does not match the resource binding"))
        self.scene_id = scene_ids[0]

    def _linked_source(self):
        uid = self.data["link_table_uid"]
        link_table = get_object_or_404(
            LinkTable, namespace=self.namespace, uid=uid, version=self.data["link_table_version"]
        )
        self._require(ActionEnum.VIEW_LINK_TABLE, ResourceEnum.LINK_TABLE.create_instance(str(uid)))
        if not self.platform:
            self._require_binding(ResourceVisibilityType.LINK_TABLE, uid)
        for link in link_table.config.get("links", []):
            for side in ("left_table", "right_table"):
                source = link.get(side, {})
                if source.get("rt_id") == self.table_id and source.get("table_type") == self.data["table_type"]:
                    configured_systems = source.get("system_ids") or []
                    requested_systems = self.data["system_ids"] or configured_systems
                    if not set(requested_systems) <= set(configured_systems):
                        raise PermissionDenied(gettext_lazy("The selected systems are outside the link table scope"))
                    return source["table_type"], requested_systems
        raise PermissionDenied(gettext_lazy("The table is outside the selected link table version"))

    def _authorize_personal_table(self, username):
        if get_bkbase_version() == BKBaseVersion.V4:
            rows = bkbase_permissions.check_current_user_result_tables([self.table_id])
            allowed = any(row["object_id"] == self.table_id and row["result"] is True for row in rows)
        else:
            allowed = (
                bkbase_permissions.user_auth_check(
                    user_id=username, action_id=UserAuthActionEnum.RT_QUERY.value, object_id=self.table_id
                )
                is True
            )
        if not allowed:
            raise PermissionDenied(gettext_lazy("The current user cannot query the result table"))

    def _authorize_project_table(self):
        if get_bkbase_version() == BKBaseVersion.V4:
            allowed = {
                row["result_table_id"] for row in bkbase_permissions.list_queryable_result_tables([self.table_id])
            }
        else:
            result = bkbase_permissions.project_data_batch_check(
                project_id=settings.BKBASE_PROJECT_ID,
                action_id=UserAuthActionEnum.RT_QUERY.value,
                object_ids=[self.table_id],
            )
            granted, denied = result["permissions"], result["no_permissions"]
            if not isinstance(granted, list) or not isinstance(denied, list):
                raise PermissionDenied(gettext_lazy("Unable to verify result table query permission"))
            allowed = set(granted) - set(denied)
        if self.table_id not in allowed:
            raise PermissionDenied(gettext_lazy("The audit project cannot query the result table"))

    def _authorize_log(self, system_ids):
        try:
            log_table_id = CollectorPlugin.build_collector_rt(self.namespace)
        except (CollectorPlugin.DoesNotExist, MetaConfigNotExistException) as error:
            raise PermissionDenied(gettext_lazy("No operation log table is configured for this namespace")) from error
        selected = set(system_ids)
        # Validate both request and stored system IDs before using them as SQL string literals.
        if (
            self.table_id != log_table_id
            or not selected
            or any(
                not isinstance(system_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", system_id)
                for system_id in selected
            )
        ):
            raise PermissionDenied(gettext_lazy("Invalid operation log preview scope"))
        systems = System.objects.filter(namespace=self.namespace, system_id__in=selected)
        if self.platform:
            systems = systems.filter(audit_status=SystemAuditStatusEnum.ACCESSED)
        else:
            scoped_system_ids = SearchLogPermission.get_scope_auth_systems(
                scope_type=ScopeType.SCENE,
                scope_id=str(self.scene_id),
                username=self.request.user.username,
            )
            systems = systems.filter(system_id__in=scoped_system_ids)
        allowed = set(systems.values_list("system_id", flat=True))
        if not selected <= allowed:
            raise PermissionDenied(gettext_lazy("The selected systems are outside the authorized scope"))
        return tuple(sorted(selected))
