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
import base64
import os
from urllib.parse import quote

from bk_resource.utils.cache import CacheTypeItem
from django.conf import settings
from django.utils.translation import gettext_lazy

from api.constants import APIProvider
from api.domains import USER_MANAGE_URL
from api.utils import get_endpoint
from core.bk_api_base import AuditBkApiResource


class UserManageResource(AuditBkApiResource, abc.ABC):
    module_name = "user_manage"
    application_only = True

    @property
    def base_url(self):
        if self.use_multi_tenant_mode():
            return get_endpoint(settings.BK_USER_APIGW_NAME, APIProvider.APIGW, stage="prod")
        return USER_MANAGE_URL


class ListUsers(UserManageResource):
    name = gettext_lazy("获取用户列表")
    method = "GET"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/api/v3/open/tenant/users/"
        return "/list_users/"

    def perform_request(self, validated_request_data):
        if not self.use_multi_tenant_mode():
            return super().perform_request(validated_request_data)
        params = dict(validated_request_data)
        fields = params.pop("fields", None)
        data = super().perform_request(params)
        requested = set(fields.split(",")) if fields else {"username", "display_name"}
        results = []
        for user in data["results"]:
            item = {"username": user["bk_username"], "display_name": user["display_name"]}
            results.append({key: value for key, value in item.items() if key in requested})
        return {"count": data["count"], "results": results}


def _department_with_path(department):
    names = [item["name"] for item in department.get("ancestors") or []]
    return {**department, "full_name": "/".join([*names, department["name"]])}


class UserDetailResource(UserManageResource, abc.ABC):
    """V3 在路径中使用用户标识，旧调用方仍传 id。"""

    @property
    def url_keys(self):
        return ["bk_username"] if self.use_multi_tenant_mode() else []

    def build_url(self, validated_request_data):
        if self.use_multi_tenant_mode():
            username = validated_request_data.pop("id", None) or validated_request_data["bk_username"]
            validated_request_data["bk_username"] = quote(str(username), safe="")
        return super().build_url(validated_request_data)


class ListUserLeaders(UserDetailResource):
    name = gettext_lazy("查询用户上级")
    method = "GET"
    action = "/api/v3/open/tenant/users/{bk_username}/leaders/"


class RetrieveUser(UserDetailResource):
    name = gettext_lazy("获取单个用户信息")
    method = "GET"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/api/v3/open/tenant/users/{bk_username}/"
        return "/retrieve_user/"

    def perform_request(self, validated_request_data):
        if not self.use_multi_tenant_mode():
            return super().perform_request(validated_request_data)
        params = dict(validated_request_data)
        fields = params.pop("fields", None)
        params.pop("lookup_field", None)
        user = super().perform_request(params)
        result = {"username": user["bk_username"]}
        result.update({key: user[key] for key in ("display_name", "status") if key in user})
        # 通知成员解析只传 id，也需要上级；部门仅在详情明确要求时查询。
        requested = set(fields.split(",")) if fields else {"leader"}
        if "leader" in requested:
            leaders = ListUserLeaders().request(params)
            result["leader"] = [{**leader, "username": leader["bk_username"]} for leader in leaders]
        if "departments" in requested:
            result["departments"] = ListUserDepartments().request(params)
        return result


class ListUserDepartments(UserDetailResource):
    name = gettext_lazy("查询用户的部门信息 (v2)")
    method = "GET"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/api/v3/open/tenant/users/{bk_username}/departments/"
        return "/list_profile_departments/"

    def perform_request(self, validated_request_data):
        if not self.use_multi_tenant_mode():
            return super().perform_request(validated_request_data)
        data = super().perform_request({**validated_request_data, "with_ancestors": "true"})
        return [_department_with_path(dept) for dept in data]

    cache_type = CacheTypeItem(key="list_profile_departments", timeout=60 * 60, user_related=False)


class ListDepartments(UserManageResource):
    name = gettext_lazy("查询部门 (v2)")
    method = "GET"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/api/v3/open/tenant/departments/"
        return "/list_departments/"

    cache_type = CacheTypeItem(key="list_departments", timeout=60 * 60, user_related=False)
    platform_authorization = True

    def perform_request(self, validated_request_data):
        params = validated_request_data
        if not self.use_multi_tenant_mode() or params.get("lookup_field") != "name" or not params.get("exact_lookups"):
            return super().perform_request(params)

        # V3 部门列表只有 parent_id；同名部门及其上级可能分布在不同页。
        departments = {}
        page = 1
        while True:
            data = super().perform_request({"page": page, "page_size": 500})
            rows = data["results"]
            previous = len(departments)
            departments.update((row["id"], row) for row in rows)
            if len(departments) >= data["count"] or len(departments) == previous:
                break
            page += 1

        matches = []
        for dept in departments.values():
            if dept["name"] != params["exact_lookups"]:
                continue
            names = [dept["name"]]
            parent = dept["parent_id"]
            seen = {dept["id"]}
            while parent:
                if parent not in departments or parent in seen:
                    break
                seen.add(parent)
                names.append(departments[parent]["name"])
                parent = departments[parent]["parent_id"]
            else:
                matches.append({**dept, "full_name": "/".join(reversed(names))})
        return {"count": len(matches), "results": matches}


class RetrieveDepartment(UserManageResource):
    name = gettext_lazy("查询单个部门信息 (v2)")
    method = "GET"

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/api/v3/open/tenant/departments/{department_id}/"
        return "/retrieve_department/"

    @property
    def url_keys(self):
        if self.use_multi_tenant_mode():
            return ["department_id"]
        return []

    def build_url(self, validated_request_data):
        # 多租户模式下 URL 占位符为 department_id，但调用方（Vision 等）统一使用 id= 传入
        # 在接口边界按租户模式映射参数键，保持调用方单租户旧路径（id）不变。
        if (
            self.use_multi_tenant_mode()
            and "id" in validated_request_data
            and "department_id" not in validated_request_data
        ):
            validated_request_data["department_id"] = validated_request_data.pop("id")
        return super().build_url(validated_request_data)

    cache_type = CacheTypeItem(key="retrieve_department", timeout=60 * 60, user_related=False)
    platform_authorization = True

    def perform_request(self, validated_request_data):
        if not self.use_multi_tenant_mode():
            return super().perform_request(validated_request_data)
        data = super().perform_request({**validated_request_data, "with_ancestors": "true"})
        return _department_with_path(data)


class BatchLookupVirtualUserResource(UserManageResource):
    """批量查找虚拟用户（多租户模式下查询 bk_admin 使用）

    设计理由：get_admin_username() 依赖此 API 查询租户内的 bk_admin 虚拟用户。
    该查询自身不能依赖管理员解析：后台任务没有登录用户，且沿用基类分流会再次
    调用 get_admin_username()，形成循环。因此多租户下直接以应用凭据出站，既不需要
    登录态，也不解析 bk_admin；单租户沿用 SDK 原生鉴权，避免其它调用方丢失鉴权信息。
    """

    name = gettext_lazy("批量查找虚拟用户")

    @property
    def action(self):
        if self.use_multi_tenant_mode():
            return "/api/v3/open/tenant/virtual-users/-/lookup/"
        return "/batch_lookup_virtual_user/"


class GetSnapshotSchema(UserManageResource):
    application_only = False
    name = gettext_lazy("获取用户快照Schema")
    method = "POST"
    base_url = settings.SNAPSHOT_USERINFO_RESOURCE_URL
    action = "/"

    def build_header(self, validated_request_data):
        headers = super().build_header(validated_request_data)
        token = "Basic {token}".format(
            token=base64.b64encode(settings.SNAPSHOT_USERINFO_RESOURCE_TOKEN.encode()).decode()
        )
        headers.update({"Authorization": token})
        return headers

    def perform_request(self, validated_request_data):
        params = {
            "method": "fetch_resource_type_schema",
            "type": os.getenv("BKAPP_SENSITIVE_USER_DATA_RESOURCE_ID", "user"),
        }
        return super().perform_request(params)

    def parse_response(self, response):
        data = super().parse_response(response)
        return data.get("properties", {})
