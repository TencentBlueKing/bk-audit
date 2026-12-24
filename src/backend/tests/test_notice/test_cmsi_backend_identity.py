# -*- coding: utf-8 -*-
"""CMSI 后台发送资源的应用身份回归（Celery 通知 Worker 无登录请求）。"""

import json
from types import SimpleNamespace
from unittest import mock

import requests
from bk_resource.exceptions import APIRequestError
from blueapps.utils.local import request_local
from django.test import SimpleTestCase, override_settings

from api.bk_cmsi.default import (
    GetMsgType,
    SendMail,
    SendMsg,
    SendRtx,
    SendVoice,
    SendWeixin,
)
from apps.notice.handlers.base import NoticeHandler
from apps.notice.senders.weixin import WeixinSender

MULTI_TENANT_SETTINGS = dict(
    BKPAAS_MULTI_TENANT_MODE=True,
    BK_TENANT_ID="tenant_review",
    BK_CMSI_APIGW_NAME="bk-cmsi",
    APP_CODE="review_app",
    SECRET_KEY="review_secret",
    OAUTH_COOKIES_PARAMS={"bk_token": "bk_token"},
    # 多租户独立部署：按部署形态关闭旧平台鉴权，发送类接口只带应用凭据
    BK_RESOURCE={
        "PLATFORM_AUTH_ENABLED": False,
        "PLATFORM_AUTH_ACCESS_USERNAME": "",
        "PLATFORM_AUTH_ACCESS_TOKEN": "",
        "LOCAL_CACHE_ENABLE": False,
    },
)

SEND_RESOURCES = (SendMail, SendRtx, SendVoice, SendMsg, SendWeixin)


def _cmsi_response():
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps({"result": True, "code": 0, "data": {}}).encode()
    return response


@override_settings(**MULTI_TENANT_SETTINGS)
class TestCMSIBackendSendIdentity(SimpleTestCase):
    """send_notice_from_db 等后台链路没有登录用户，发送/查询类接口须以应用身份出站。

    bk-cmsi 认证头只支持 bk_app_code / bk_app_secret；多租户独立部署按部署形态关闭旧平台鉴权，
    出站不得携带 bk_username / access_token 等用户或旧平台账号信息。
    """

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch("api.utils.APIGW_URL_FORMAT", "https://{api_name}.invalid/{stage}"))
        self.enterContext(mock.patch("blueapps.utils.request_provider.get_local_request", return_value=None))
        self.admin_lookup = self.enterContext(
            mock.patch("core.bk_api_base.get_admin_username", return_value="should_not_be_used")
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
        with mock.patch.object(endpoint.session, "request", return_value=_cmsi_response()) as transport:
            request = getattr(endpoint.request, "cacheless", endpoint.request)
            request(params)
        return transport.call_args.kwargs

    def test_backend_send_resources_reach_gateway_with_app_identity(self):
        """无登录请求 + 多租户：邮件、企微等发送接口均能到达模拟传输。"""
        with self.backend_process():
            for resource_class in SEND_RESOURCES:
                with self.subTest(resource=resource_class.__name__):
                    sent = self.send(
                        resource_class,
                        {
                            "receiver__username": ["review_user"],
                            "title": "review title",
                            "content": "review content",
                        },
                    )
                    auth = json.loads(sent["headers"]["x-bkapi-authorization"])
                    self.assertEqual(auth, {"bk_app_code": "review_app", "bk_app_secret": "review_secret"})
                    self.assertEqual(sent["headers"]["X-Bk-Tenant-Id"], "tenant_review")
                    self.assertNotIn("cookie", sent["headers"])
        self.admin_lookup.assert_not_called()

    def test_sms_and_weixin_translate_only_at_transport_boundary(self):
        sms = {"msg_type": "sms", "title": "t", "content": "hello", "receiver__username": ["a"]}
        self.assertEqual(self.send(SendMsg, sms)["json"], {"content": "hello", "receiver__username": ["a"]})
        sender = WeixinSender(
            ["a"], "t", SimpleNamespace(to_string=lambda: "msg"), url="https://example.org", wx_qy_agentid="agent"
        )
        for _ in range(2):
            self.assertEqual(
                self.send(SendWeixin, sender._build_params())["json"],
                {
                    "receiver__username": ["a"],
                    "url": "https://example.org",
                    "wx_qy_agentid": "agent",
                    "message_data": {"heading": "t", "message": "msg"},
                },
            )

    def test_cmsi_v1_preserves_partial_success_and_failed_receivers(self):
        resource = SendMail()
        for failed in ([], ["b"]):
            payload = {"data": {"summary": {"failed": len(failed)}, "failed": failed}}
            with mock.patch.object(resource.session, "request", return_value=mock.Mock(json=lambda: payload)):
                self.assertEqual(resource.request(receiver__username=["a", "b"]), payload)
        response = _cmsi_response()
        response.status_code = 500
        response._content = json.dumps(
            {"error": {"code": "INTERNAL", "message": "error", "data": {"failed": ["a"]}}}
        ).encode()
        with mock.patch.object(resource.session, "request", return_value=response), self.assertRaises(
            APIRequestError
        ) as err:
            resource.request(receiver__username=["a"])
        self.assertEqual(err.exception.data["failed"], ["a"])
        self.assertIn("INTERNAL", str(err.exception))

    def test_personal_query_resource_without_login_uses_app_identity(self):
        """查询类接口无登录用户时仅以应用凭据出站，不借用个人身份。"""
        endpoint = GetMsgType()
        request = getattr(endpoint.request, "cacheless", endpoint.request)
        with self.web_process(), mock.patch.object(endpoint.session, "get", return_value=_cmsi_response()) as transport:
            request({})
        auth = json.loads(transport.call_args.kwargs["headers"]["x-bkapi-authorization"])
        self.assertEqual(auth, {"bk_app_code": "review_app", "bk_app_secret": "review_secret"})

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
            for resource_class in (SendMail, SendRtx):
                with self.subTest(resource=resource_class.__name__):
                    sent = self.send(
                        resource_class,
                        {
                            "receiver__username": ["review_user"],
                            "title": "review title",
                            "content": "review content",
                        },
                    )
                    auth = json.loads(sent["headers"]["x-bkapi-authorization"])
                    self.assertEqual(auth["bk_app_code"], "review_app")
                    self.assertEqual(auth["bk_username"], "legacy_user")
                    self.assertEqual(auth["access_token"], "legacy_token")
                    self.assertNotIn("X-Bk-Tenant-Id", sent["headers"])

    def test_notice_worker_without_login_delivers_mail_and_rtx(self):
        """通知 Worker 回归：邮件与企微均出站，不再被记为失败并写入 schedule_at。"""
        notice = SimpleNamespace(
            id=7,
            receivers=["review_user"],
            msg_type=["mail", "rtx"],
            title="old_title",
            content="old_content",
            schedule_at=None,
            schedule_result=None,
            debug_info="",
            save=mock.Mock(),
        )
        content = SimpleNamespace(to_string=lambda: "review content")
        builder = mock.Mock()
        builder.build_msg.side_effect = lambda **kwargs: (
            "review title",
            content,
            None,
            {"_mail_template": "mail body"},
        )
        sent = []

        def fake_request(_session, method, url, **kwargs):
            sent.append({"url": url, "headers": kwargs.get("headers") or {}, "json": kwargs.get("json") or {}})
            return _cmsi_response()

        with self.backend_process(), mock.patch(
            "apps.notice.handlers.base.BUILDERS", {"risk": mock.Mock(return_value=builder)}
        ), mock.patch.object(requests.Session, "request", new=fake_request):
            NoticeHandler(0, "risk", "", [notice])._send(notice, need_agg=False)

        self.assertEqual(len(sent), 2)
        self.assertEqual({row["url"].rsplit("/", 2)[-2] for row in sent}, {"send_mail", "send_rtx"})
        for row in sent:
            auth = json.loads(row["headers"]["x-bkapi-authorization"])
            self.assertEqual(auth, {"bk_app_code": "review_app", "bk_app_secret": "review_secret"})
            self.assertEqual(row["headers"]["X-Bk-Tenant-Id"], "tenant_review")
        self.assertTrue(notice.schedule_result)
        self.assertIsNotNone(notice.schedule_at)
        self.assertNotIn("Error", notice.debug_info)
        self.assertNotIn("Traceback", notice.debug_info)
        notice.save.assert_called_once()
