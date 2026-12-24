# -*- coding: utf-8 -*-
import json
from contextlib import ExitStack
from unittest import mock

import requests
from django.test import SimpleTestCase, override_settings

from api.bk_itsm_v4.default import (
    SystemMigrate,
    SystemWorkflowList,
    TicketCreate,
    TicketDetail,
)
from core.tenant import get_admin_username


def _mock_response(data):
    response = mock.MagicMock()
    response.json.return_value = {"data": data, "request_id": "request-id"}
    response.raise_for_status.return_value = None
    response.request.url = "http://bkitsm.test"
    return response


class TestSystemWorkflowListBuildHeader(SimpleTestCase):
    @mock.patch("api.bk_itsm_v4.default.get_itsm_v4_system_token", return_value="")
    def test_build_header_without_token_keeps_parent_headers(self, _mock_token):
        resource = SystemWorkflowList()

        headers = resource.build_header({})

        # 平台鉴权头由父类注入，未配置 system_token 时不加 SYSTEM-TOKEN
        self.assertNotIn("SYSTEM-TOKEN", headers)

    @mock.patch("api.bk_itsm_v4.default.get_itsm_v4_system_token", return_value="global-system-token")
    def test_build_header_uses_global_token(self, _mock_token):
        resource = SystemWorkflowList()

        headers = resource.build_header({})

        self.assertEqual(headers["SYSTEM-TOKEN"], "global-system-token")

    @mock.patch("api.bk_itsm_v4.default.get_itsm_v4_system_token", return_value="global-system-token")
    def test_build_header_request_token_overrides_global(self, _mock_token):
        resource = SystemWorkflowList()

        headers = resource.build_header({"system_token": "request-system-token"})

        self.assertEqual(headers["SYSTEM-TOKEN"], "request-system-token")


class TestSystemWorkflowListRequest(SimpleTestCase):
    @mock.patch("api.bk_itsm_v4.default.get_itsm_v4_system_token", return_value="global-system-token")
    def test_request_sends_system_token_header(self, _mock_token):
        resource = SystemWorkflowList()
        resource.session.request = mock.Mock(return_value=_mock_response({"count": 0, "items": []}))

        resource.request({})

        kwargs = resource.session.request.call_args.kwargs
        self.assertEqual(kwargs["headers"]["SYSTEM-TOKEN"], "global-system-token")

    @mock.patch("api.bk_itsm_v4.default.get_itsm_v4_system_token", return_value="")
    def test_request_without_token_has_no_system_token_header(self, _mock_token):
        resource = SystemWorkflowList()
        resource.session.request = mock.Mock(return_value=_mock_response({"count": 0, "items": []}))

        resource.request({})

        kwargs = resource.session.request.call_args.kwargs
        self.assertNotIn("SYSTEM-TOKEN", kwargs["headers"])


def _gateway_response(data):
    """构造网关标准响应，parse_response 返回其中的 data。"""
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps({"result": True, "code": 0, "data": data}).encode()
    return response


MULTI_TENANT_BACKEND_SETTINGS = dict(
    BKPAAS_MULTI_TENANT_MODE=True,
    BK_TENANT_ID="tenant_review",
    BK_CW_AITSM_APIGW_NAME="itsm-apigw",
    BK_USER_APIGW_NAME="bkuser-apigw",
    APP_CODE="review_app",
    SECRET_KEY="review_secret",
    # 多租户独立部署：按部署形态关闭旧平台鉴权，保留无登录用户/无管理员缓存的真实条件
    BK_RESOURCE={
        "PLATFORM_AUTH_ENABLED": False,
        "PLATFORM_AUTH_ACCESS_USERNAME": "",
        "PLATFORM_AUTH_ACCESS_TOKEN": "",
        "LOCAL_CACHE_ENABLE": False,
    },
)


@override_settings(**MULTI_TENANT_BACKEND_SETTINGS)
class TestBackendTicketWithoutAdminCache(SimpleTestCase):
    """复审回归：后台发单/查单首次解析 bk_admin 时，虚拟用户查询须独立走应用态。

    场景：多租户独立部署（关闭旧平台鉴权）、Celery 无登录用户、get_admin_username 缓存未命中。
    只 mock 传输层，让鉴权分流与虚拟用户网关链路真实执行；若虚拟用户查询回落到
    用户态，会在调用 ITSM 之前抛 PermissionDenied（再被包装成 ValueError）。
    """

    ADMIN = "bk_admin_review"
    TENANT = "tenant_review"

    def setUp(self):
        super().setUp()
        # 关键：清空 lru_cache，确保真的走虚拟用户查询，而不是命中已有管理员结果
        get_admin_username.cache_clear()
        self.addCleanup(get_admin_username.cache_clear)
        self.sent = []
        sent = self.sent
        admin = self.ADMIN

        # patch 到 Session 类上后会绑定 session 实例，首参仅占位
        def fake_request(_session, method, url, **kwargs):
            sent.append({"url": url, "headers": kwargs.get("headers") or {}})
            if "virtual-users" in url:
                return _gateway_response([{"bk_username": admin}])
            return _gateway_response({"sn": "SN-REVIEW", "current_status": "RUNNING"})

        stack = ExitStack()
        self.addCleanup(stack.close)
        # 无登录用户 + 后台进程（Celery 没有 Web request）
        stack.enter_context(mock.patch("blueapps.utils.request_provider.get_local_request", return_value=None))
        stack.enter_context(mock.patch("bk_resource.contrib.bk_api.is_backend", return_value=True))
        # 只 mock 传输层，不 mock get_admin_username / BatchLookupVirtualUserResource
        stack.enter_context(mock.patch.object(requests.Session, "request", new=fake_request))

    def _assert_backend_app_identity(self, label):
        self.assertEqual(len(self.sent), 2, f"{label}: 应有虚拟用户查询与 ITSM 两次出站")
        lookup, itsm = self.sent

        self.assertIn("virtual-users", lookup["url"])
        self.assertEqual(lookup["headers"]["X-Bk-Tenant-Id"], self.TENANT)
        lookup_auth = json.loads(lookup["headers"]["x-bkapi-authorization"])
        self.assertEqual(
            lookup_auth,
            {"bk_app_code": "review_app", "bk_app_secret": "review_secret"},
            "虚拟用户查询须仅以应用凭据出站（无 bk_username / access_token），不依赖登录用户、不解析 bk_admin",
        )

        self.assertEqual(itsm["headers"]["X-Bk-Tenant-Id"], self.TENANT)
        itsm_auth = json.loads(itsm["headers"]["x-bkapi-authorization"])
        self.assertEqual(itsm_auth["bk_username"], self.ADMIN, "ITSM 出站身份须为虚拟用户接口返回的 bk_admin")
        self.assertNotIn("access_token", itsm_auth)

    def test_ticket_create_without_login_user_and_admin_cache(self):
        TicketCreate().request({"operator": self.ADMIN, "workflow_key": "wf", "form_data": {}, "is_submit": True})
        self._assert_backend_app_identity("发单")

    def test_ticket_detail_without_login_user_and_admin_cache(self):
        TicketDetail().request({"sn": "SN-REVIEW"})
        self._assert_backend_app_identity("查单")


class TestSystemMigrateResponse(SimpleTestCase):
    def test_success_response_is_unpacked_to_data(self):
        """框架解包网关响应，只返回 data。"""
        resource = SystemMigrate()
        response = mock.MagicMock()
        response.json.return_value = {
            "result": True,
            "code": "20000",
            "message": "success",
            "data": {"message": "ok"},
            "request_id": "request-id",
        }
        response.raise_for_status.return_value = None
        response.request.url = "http://bkitsm.test"
        resource.session.request = mock.Mock(return_value=response)

        self.assertEqual(resource.request({"file": "placeholder"}), {"message": "ok"})
