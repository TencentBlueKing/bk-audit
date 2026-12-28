# -*- coding: utf-8 -*-
"""init_event 后台应用身份回归：多租户独立部署下无登录请求仍可查询集群配置。"""

import json
from contextlib import ExitStack
from types import SimpleNamespace
from unittest import mock

import requests
from blueapps.utils.local import request_local
from django.test import RequestFactory, SimpleTestCase, override_settings

from api.bk_base.default import GetMyRawdataList
from api.bk_monitor.default import GetClusterInfo
from core.tenant import get_admin_username
from services.web.entry.constants import INIT_EVENT_FINISHED_KEY
from services.web.entry.init.base import SystemInitHandler
from services.web.query.utils.elastic import ElasticHandler
from services.web.risk.handlers.event import EventHandler

MULTI_TENANT_INIT_SETTINGS = dict(
    BKPAAS_MULTI_TENANT_MODE=True,
    BK_TENANT_ID="tenant_review",
    BK_MONITOR_APIGW_NAME="bk-monitor",
    BK_BASE_APIGW_NAME="bk-base",
    APP_CODE="review_app",
    SECRET_KEY="review_secret",
    OAUTH_COOKIES_PARAMS={"bk_token": "bk_token"},
    # 多租户独立部署：按部署形态关闭旧平台鉴权；init Job 后台身份只依赖应用凭据与租户管理员
    BK_RESOURCE={
        "PLATFORM_AUTH_ENABLED": False,
        "PLATFORM_AUTH_ACCESS_USERNAME": "",
        "PLATFORM_AUTH_ACCESS_TOKEN": "",
        "LOCAL_CACHE_ENABLE": False,
    },
)


def _cluster_response():
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps(
        {
            "result": True,
            "code": 0,
            "data": [
                {
                    "cluster_config": {"domain_name": "es.invalid", "port": 9200},
                    "auth_info": {"username": "es_user", "password": "es_secret"},
                }
            ],
        }
    ).encode()
    return response


def _virtual_user_response():
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps({"result": True, "code": 0, "data": [{"bk_username": "bk_admin_review"}]}).encode()
    return response


@override_settings(**MULTI_TENANT_INIT_SETTINGS)
class TestInitEventBackendIdentity(SimpleTestCase):
    """init_event / 后台事件写入共用 EventHandler，集群配置查询须以应用身份出站。"""

    ADMIN = "bk_admin_review"

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch("api.utils.APIGW_URL_FORMAT", "https://{api_name}.invalid/{stage}"))
        self.enterContext(mock.patch("blueapps.utils.request_provider.get_local_request", return_value=None))
        self.admin_lookup = self.enterContext(
            mock.patch("core.bk_api_base.get_admin_username", return_value=self.ADMIN)
        )

        try:
            previous_request = request_local.request
        except AttributeError:
            previous_request = None
        request_local.request = None
        self.addCleanup(setattr, request_local, "request", previous_request)

    @staticmethod
    def backend_process():
        return mock.patch("bk_resource.contrib.bk_api.is_backend", return_value=True)

    @staticmethod
    def web_process():
        return mock.patch("bk_resource.contrib.bk_api.is_backend", return_value=False)

    @staticmethod
    def send(resource_class, params):
        endpoint = resource_class()
        transport_method = "get" if endpoint.method == "GET" else "request"
        with mock.patch.object(endpoint.session, transport_method, return_value=_cluster_response()) as transport:
            request = getattr(endpoint.request, "cacheless", endpoint.request)
            request(params)
        # GET 分支的 url 是位置参数，POST 分支的 url 在 kwargs 中
        sent = dict(transport.call_args.kwargs)
        if "url" not in sent and transport.call_args.args:
            sent["url"] = transport.call_args.args[0]
        return sent

    def test_cluster_info_reaches_gateway_with_app_identity(self):
        """多租户独立部署 + 无登录用户：集群查询以应用身份出站，不依赖旧平台凭据。"""
        with self.backend_process():
            sent = self.send(
                GetClusterInfo,
                {"cluster_type": "elasticsearch", "cluster_id": 42, "is_plain_text": True},
            )
        auth = json.loads(sent["headers"]["x-bkapi-authorization"])
        self.assertEqual(
            auth,
            {
                "bk_app_code": "review_app",
                "bk_app_secret": "review_secret",
                "bk_username": self.ADMIN,
            },
        )
        self.assertNotIn("access_token", auth)
        self.assertEqual(sent["headers"]["X-Bk-Tenant-Id"], "tenant_review")
        self.assertTrue(sent["url"].endswith("/app/metadata/get_cluster_info/"))
        self.admin_lookup.assert_called_once_with("tenant_review")

    def test_web_resources_keep_personal_identity(self):
        """同基类前端资源仍是用户态，未被一并改成后台应用身份。"""
        web_request = RequestFactory().get("/audit/")
        web_request.user = SimpleNamespace(username="fixture_user", is_authenticated=True)
        web_request.COOKIES = {"bk_token": "fixture_user_token"}

        with self.web_process(), mock.patch("api.bk_base.default.get_local_request", return_value=web_request):
            sent = self.send(GetMyRawdataList, {"_request": web_request})

        auth = json.loads(sent["headers"]["x-bkapi-authorization"])
        self.assertEqual(auth["bk_username"], "fixture_user")
        self.assertEqual(auth["bk_token"], "fixture_user_token")
        self.admin_lookup.assert_not_called()

    @override_settings(
        BKPAAS_MULTI_TENANT_MODE=False,
        BK_RESOURCE={
            "PLATFORM_AUTH_ENABLED": True,
            "PLATFORM_AUTH_ACCESS_USERNAME": "legacy_user",
            "PLATFORM_AUTH_ACCESS_TOKEN": "legacy_token",
            "LOCAL_CACHE_ENABLE": False,
        },
    )
    def test_single_tenant_keeps_legacy_platform_auth(self):
        """单租户沿用 SDK 原生平台鉴权，行为不变。"""
        with self.backend_process():
            sent = self.send(GetClusterInfo, {"cluster_type": "elasticsearch", "cluster_id": 42})
        auth = json.loads(sent["headers"]["x-bkapi-authorization"])
        self.assertEqual(auth["bk_username"], "legacy_user")
        self.assertEqual(auth["access_token"], "legacy_token")
        self.assertNotIn("X-Bk-Tenant-Id", sent["headers"])
        self.assertTrue(sent["url"].endswith("/metadata_get_cluster_info/"))
        self.admin_lookup.assert_not_called()

    def test_init_event_without_login_in_multitenant_deployment(self):
        """init 回归：SystemInitHandler.init_event 能完成集群查询并创建事件 RT。"""
        sent = []

        def fake_get(_session, url, **kwargs):
            sent.append({"url": url, "headers": kwargs.get("headers") or {}})
            return _cluster_response()

        with ExitStack() as stack:
            stack.enter_context(self.backend_process())
            # 绕开 GetClusterInfo 的缓存包装，让真实鉴权链路与模拟传输执行
            stack.enter_context(mock.patch.object(GetClusterInfo, "cache_type", None))
            stack.enter_context(mock.patch.object(SystemInitHandler, "pre_check", return_value=False))
            post_init = stack.enter_context(mock.patch.object(SystemInitHandler, "post_init"))
            stack.enter_context(mock.patch("services.web.risk.handlers.event.GlobalMetaConfig.get", return_value=42))
            stack.enter_context(mock.patch.object(ElasticHandler, "get_client", return_value=mock.Mock()))
            update_rt = stack.enter_context(mock.patch.object(EventHandler, "update_or_create_rt"))
            stack.enter_context(mock.patch.object(requests.Session, "get", new=fake_get))

            SystemInitHandler().init_event()

        self.assertEqual(len(sent), 1)
        auth = json.loads(sent[0]["headers"]["x-bkapi-authorization"])
        self.assertEqual(auth["bk_username"], self.ADMIN)
        self.assertNotIn("access_token", auth)
        self.assertEqual(sent[0]["headers"]["X-Bk-Tenant-Id"], "tenant_review")
        update_rt.assert_called_once_with()
        post_init.assert_called_once_with(INIT_EVENT_FINISHED_KEY)

    def test_init_event_without_admin_cache_still_reaches_gateway(self):
        """首次 init 管理员缓存未命中：虚拟用户查询独立走应用态，集群查询仍出站。"""
        sent = []

        def fake_request(_session, method, url, **kwargs):
            sent.append({"url": url, "headers": kwargs.get("headers") or {}})
            if "virtual-users" in url:
                return _virtual_user_response()
            return _cluster_response()

        get_admin_username.cache_clear()
        self.addCleanup(get_admin_username.cache_clear)
        with ExitStack() as stack:
            stack.enter_context(self.backend_process())
            # 不再固定管理员解析结果，让 bk_admin 虚拟用户查询真实执行
            stack.enter_context(mock.patch("core.bk_api_base.get_admin_username", side_effect=get_admin_username))
            stack.enter_context(mock.patch.object(GetClusterInfo, "cache_type", None))
            stack.enter_context(mock.patch.object(SystemInitHandler, "pre_check", return_value=False))
            stack.enter_context(mock.patch.object(SystemInitHandler, "post_init"))
            stack.enter_context(mock.patch("services.web.risk.handlers.event.GlobalMetaConfig.get", return_value=42))
            stack.enter_context(mock.patch.object(ElasticHandler, "get_client", return_value=mock.Mock()))
            stack.enter_context(mock.patch.object(EventHandler, "update_or_create_rt"))
            stack.enter_context(mock.patch.object(requests.Session, "request", new=fake_request))

            SystemInitHandler().init_event()

        self.assertEqual(len(sent), 2)
        lookup, cluster = sent
        self.assertIn("virtual-users", lookup["url"])
        self.assertEqual(
            json.loads(lookup["headers"]["x-bkapi-authorization"]),
            {"bk_app_code": "review_app", "bk_app_secret": "review_secret"},
        )
        self.assertEqual(json.loads(cluster["headers"]["x-bkapi-authorization"])["bk_username"], self.ADMIN)
        self.assertEqual(cluster["headers"]["X-Bk-Tenant-Id"], "tenant_review")
