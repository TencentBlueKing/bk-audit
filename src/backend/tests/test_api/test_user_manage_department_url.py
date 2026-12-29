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
software distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the License for the
specific language governing permissions and limitations under the License.
"""

from unittest import mock

from django.core.cache.backends.locmem import LocMemCache
from django.test import override_settings

from api.user_manage.default import (
    BatchQueryUserDisplayInfo,
    ListDepartments,
    ListUserDepartments,
    ListUsers,
    RetrieveDepartment,
    RetrieveUser,
)
from apps.meta.resources import RetrieveUserResource
from apps.user_manage.display import format_users, user_display_names
from apps.user_manage.resources import RetrieveLeader
from tests.base import TestCase


class _FakeUser:
    bk_username = "tester"
    username = "tester"
    is_authenticated = True


class _FakeRequest:
    user = _FakeUser()
    COOKIES = {}


class UserManageDepartmentUrlTest(TestCase):
    """验证 user_manage 部门相关资源在多租户/单租户下的 URL 拼装参数映射
    约定：
    - 多租户：调用方传 id=，资源层映射为 department_id / bk_username 后由 build_url()
      消费进路径占位符；这些键在 before_request 阶段从最终 query 剥离，不再重复发送。
    - 单租户：保持原有 id 路径（id 作为 query string 经 session.get(params=...) 传出），行为不变。
    多租户部门接口即使在登录上下文也使用应用身份。
    两个资源均为 user_related=False 的缓存资源，缓存 key 不区分租户模式/登录态，用例统一走
    request.cacheless，避免多租户与单租户用例命中同一份 Redis 残留缓存。
    """

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    @mock.patch("requests.Session.get")
    def test_display_batches(self, get):
        get.side_effect = [
            mock.Mock(
                json=lambda: {
                    "data": [{"bk_username": "u1", "display_name": "Alice"}, {"bk_username": "u2", "display_name": " "}]
                }
            ),
            mock.Mock(json=lambda: {"data": []}),
        ]
        ids = [f"u{i}" for i in range(101)]
        names = user_display_names(ids + ["u1", ""])
        self.assertEqual(names, {"u1": "Alice"})
        self.assertEqual(format_users(["u1", "u2", "u1"], names), "Alice,u2,Alice")
        self.assertEqual(get.call_count, 2)
        for call, batch in zip(get.call_args_list, [ids[:100], ids[100:]]):
            self.assertTrue(call.args[0].endswith("/api/v3/open/tenant/users/-/display_info/"))
            self.assertEqual(call.kwargs["timeout"], 2)
            self.assertEqual(call.kwargs["params"], {"bk_usernames": ",".join(batch)})

    @override_settings(BKPAAS_MULTI_TENANT_MODE=False)
    @mock.patch("requests.Session.get")
    def test_display_single_tenant(self, get):
        self.assertEqual(user_display_names(["admin"]), {})
        get.assert_not_called()

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    @mock.patch.object(BatchQueryUserDisplayInfo, "perform_request")
    def test_display_lookup_failure(self, lookup):
        lookup.side_effect = [[{"bk_username": "u1", "display_name": "Alice"}], TimeoutError()]
        self.assertEqual(user_display_names([]), {})
        self.assertEqual(user_display_names([f"u{i}" for i in range(201)]), {"u1": "Alice"})
        self.assertEqual(lookup.call_count, 2)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    @mock.patch("apps.user_manage.display.monotonic", side_effect=[0, 0, 6])
    @mock.patch.object(BatchQueryUserDisplayInfo, "perform_request", return_value=[])
    def test_display_lookup_budget(self, lookup, _clock):
        self.assertEqual(user_display_names([f"u{i}" for i in range(201)]), {})
        lookup.assert_called_once()

    def _mock_get(self, resource):
        """mock session.get，使 request.cacheless() 不发起真实网络请求，并捕获最终 URL 与 params。"""
        response = mock.Mock()
        department = {"id": 20, "name": "Dept", "ancestors": []}
        data = [department] if isinstance(resource, ListUserDepartments) else department
        response.json.return_value = {"result": True, "code": 0, "data": data}
        response.raise_for_status.return_value = None
        resource.session.get = mock.Mock(return_value=response)
        return resource.session.get

    def _with_login(self):
        """模拟登录用户请求。"""
        return mock.patch("blueapps.utils.request_provider.get_local_request", lambda: _FakeRequest())

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    def test_notification_and_user_card_only_call_leaders(self):
        def get(url, **kwargs):
            self.assertEqual(kwargs["params"], {})
            self.assertTrue(url.endswith("/users/u123/leaders/"))
            return mock.Mock(json=lambda: {"data": [{"bk_username": "u456", "login_name": "boss"}]})

        with mock.patch("requests.Session.get", side_effect=get) as request:
            self.assertEqual(RetrieveLeader().request.cacheless(id="u123"), "u456")
            user = RetrieveUser().request(id="u123", lookup_field="username", fields="leader")
            self.assertEqual(user["username"], "u123")
            self.assertEqual(user["leader"][0]["username"], "u456")
            self.assertEqual(request.call_count, 2)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    def test_optional_relations_and_empty_leader(self):
        with mock.patch("requests.Session.get") as get:
            get.return_value = mock.Mock(json=lambda: {"data": []})
            self.assertEqual(RetrieveUser().request(id="abc", fields="leader")["leader"], [])
            self.assertEqual(get.call_count, 1)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    def test_partial_detail_does_not_hide_leaders_on_next_request(self):
        cache = LocMemCache(self.id(), {})
        self.addCleanup(cache.clear)
        responses = [[{"bk_username": "leader42", "display_name": "Bob"}]]
        with mock.patch.object(RetrieveUserResource, "cache", cache), mock.patch(
            "requests.Session.get",
            side_effect=[mock.Mock(json=mock.Mock(return_value={"data": row})) for row in responses],
        ):
            detail = RetrieveUserResource()
            detail.request(id="user42", fields="username")
            result = detail.request(id="user42", fields="username,leader")
            self.assertEqual(result["leader"][0]["username"], "leader42")

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    def test_multi_tenant_list_users_does_not_request_directory(self):
        with mock.patch("requests.Session.get") as get:
            self.assertEqual(ListUsers().request(page=2, page_size=1), {"count": 0, "results": []})
            get.assert_not_called()

    @override_settings(BKPAAS_MULTI_TENANT_MODE=False)
    def test_single_tenant_list_users_keeps_pagination_and_fields(self):
        params = {"page": 2, "page_size": 1, "fields": "id,username,display_name"}
        data = {"count": 1, "results": [{"id": 42, "username": "alice", "display_name": "Alice"}]}
        with mock.patch("requests.Session.get", return_value=mock.Mock(json=lambda: {"data": data})) as get:
            self.assertEqual(ListUsers().request(**params), data)
            self.assertTrue(get.call_args.args[0].endswith("/list_users/"))
            self.assertEqual(get.call_args.kwargs["params"], params)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=False)
    def test_user_detail_keeps_legacy_query_and_response(self):
        resource = RetrieveUser()
        params = {"id": "alice", "lookup_field": "username", "fields": "username,id"}
        payload = {"username": "alice", "id": 123}
        with mock.patch.object(resource.session, "get", return_value=mock.Mock(json=lambda: {"data": payload})) as get:
            self.assertEqual(resource.request(params), payload)
            self.assertTrue(get.call_args.args[0].endswith("/retrieve_user/"))
            self.assertEqual(get.call_args.kwargs["params"], params)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    def test_department_paths(self):
        dept = {"id": 3, "name": "C", "ancestors": [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}]}
        for resource, data in [(ListUserDepartments(), [dept]), (RetrieveDepartment(), dept)]:
            with mock.patch.object(resource.session, "get", return_value=mock.Mock(json=lambda: {"data": data})) as get:
                result = resource.request.cacheless(id="3")
                self.assertEqual(get.call_args.kwargs["params"], {"with_ancestors": "true"})
                self.assertEqual((result[0] if isinstance(result, list) else result)["full_name"], "A/B/C")

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    def test_department_name_lookup_includes_all_matching_paths(self):
        pages = [
            [{"id": 1, "name": "A", "parent_id": None}, {"id": 2, "name": "C", "parent_id": 1}],
            [{"id": 3, "name": "C", "parent_id": 4}, {"id": 4, "name": "B", "parent_id": None}],
        ]

        def get(url, params, **kwargs):
            return mock.Mock(json=lambda: {"data": {"count": 4, "results": pages[params["page"] - 1]}})

        resource = ListDepartments()
        with mock.patch.object(resource.session, "get", side_effect=get):
            result = resource.request.cacheless(lookup_field="name", exact_lookups="C")
        self.assertEqual([d["full_name"] for d in result["results"]], ["A/C", "B/C"])
        self.assertEqual(result["count"], 2)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    def test_multi_tenant_retrieve_department_maps_id_to_department_id(self):
        """多租户：id 应映射为 department_id 拼进 URL，且不再作为 query 参数发送"""
        resource = RetrieveDepartment()
        session_get = self._mock_get(resource)
        with self._with_login():
            resource.request.cacheless({"id": "20"})

        url = session_get.call_args.args[0]
        params = session_get.call_args.kwargs["params"]
        self.assertIn("/api/v3/open/tenant/departments/20/", url)
        # 路径占位符已弹出，不再以 query 参数形式发送
        self.assertNotIn("id", params)
        self.assertNotIn("department_id", params)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    def test_multi_tenant_list_user_departments_maps_id_to_bk_username(self):
        """多租户：id 应映射为 bk_username 拼进 URL，且不再作为 query 参数发送"""
        resource = ListUserDepartments()
        session_get = self._mock_get(resource)
        with self._with_login():
            resource.request.cacheless({"id": "tester"})

        url = session_get.call_args.args[0]
        params = session_get.call_args.kwargs["params"]
        self.assertIn("/api/v3/open/tenant/users/tester/departments/", url)
        self.assertNotIn("id", params)
        self.assertNotIn("bk_username", params)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    def test_multi_tenant_no_double_mapping_when_target_key_present(self):
        """多租户：调用方已传 department_id 时不应二次映射/丢值"""
        resource = RetrieveDepartment()
        session_get = self._mock_get(resource)
        with self._with_login():
            resource.request.cacheless({"department_id": "99"})

        url = session_get.call_args.args[0]
        params = session_get.call_args.kwargs["params"]
        self.assertIn("/api/v3/open/tenant/departments/99/", url)
        self.assertNotIn("id", params)
        self.assertNotIn("department_id", params)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=False)
    def test_single_tenant_retrieve_department_keeps_id_query(self):
        """单租户：id 仍作为 query string 经 params 传出，URL 保持旧路径（无租户占位符）"""
        resource = RetrieveDepartment()
        session_get = self._mock_get(resource)
        resource.request.cacheless({"id": "20"})

        url = session_get.call_args.args[0]
        params = session_get.call_args.kwargs["params"]
        self.assertEqual(params.get("id"), "20")
        self.assertNotIn("/api/v3/open/tenant/departments/", url)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=False)
    def test_single_tenant_list_user_departments_keeps_id_query(self):
        """单租户：id 仍作为 query string 经 params 传出，URL 保持旧路径（无租户占位符）"""
        resource = ListUserDepartments()
        session_get = self._mock_get(resource)
        resource.request.cacheless({"id": "tester"})

        url = session_get.call_args.args[0]
        params = session_get.call_args.kwargs["params"]
        self.assertEqual(params.get("id"), "tester")
        self.assertNotIn("/api/v3/open/tenant/users/", url)
