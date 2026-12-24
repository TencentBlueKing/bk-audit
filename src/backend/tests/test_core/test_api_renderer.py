# -*- coding: utf-8 -*-

import json
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase
from rest_framework.exceptions import ErrorDetail

from core.utils.renderers import APIRenderer


class TestAPIRenderer(SimpleTestCase):
    def _render_error(self, data):
        response = SimpleNamespace(status_code=400, data=data)
        request = SimpleNamespace(otel_trace_id=None)
        with mock.patch("blueapps.utils.request_provider.get_or_create_local_request_id", return_value="req-id"):
            rendered = APIRenderer().render(
                data=None,
                renderer_context={
                    "response": response,
                    "request": request,
                },
            )
        return json.loads(rendered)

    def _render_success(self, data):
        response = SimpleNamespace(status_code=200, data=data)
        request = SimpleNamespace(otel_trace_id=None)
        with mock.patch("blueapps.utils.request_provider.get_or_create_local_request_id", return_value="req-id"):
            rendered = APIRenderer().render(
                data=data,
                renderer_context={
                    "response": response,
                    "request": request,
                },
            )
        return json.loads(rendered)

    def test_api_tool_execute_404_uses_business_message(self):
        payload = self._render_success(
            {
                "data": {
                    "status_code": 404,
                    "result": {"result": False, "message": "No Risk matches the given query."},
                    "err_type": "none",
                    "message": "",
                },
                "tool_type": "api",
            }
        )

        self.assertEqual(payload["message"], "No Risk matches the given query.")
        self.assertEqual(payload["data"]["data"]["message"], "")
        self.assertTrue(payload["result"])
        self.assertEqual(payload["code"], 0)

    def test_api_tool_execute_403_uses_business_message(self):
        payload = self._render_success(
            {
                "data": {
                    "status_code": 403,
                    "result": {"result": False, "message": "permission denied"},
                    "err_type": "none",
                    "message": "",
                },
                "tool_type": "api",
            }
        )

        self.assertEqual(payload["message"], "permission denied")

    def test_api_tool_execute_400_uses_business_message(self):
        payload = self._render_success(
            {
                "data": {
                    "status_code": 400,
                    "result": {"result": False, "message": "invalid param"},
                    "err_type": "none",
                    "message": "",
                },
                "tool_type": "api",
            }
        )

        self.assertEqual(payload["message"], "invalid param")

    def test_api_tool_execute_500_uses_business_message(self):
        payload = self._render_success(
            {
                "data": {
                    "status_code": 500,
                    "result": {"result": False, "message": "internal"},
                    "err_type": "none",
                    "message": "",
                },
                "tool_type": "api",
            }
        )

        self.assertEqual(payload["message"], "internal")

    def test_attachment_error_after_http_200_shows_platform_message(self):
        payload = self._render_success(
            {
                "tool_type": "api",
                "data": {
                    "status_code": 200,
                    "err_type": "request_error",
                    "message": "文件转存失败",
                    "result": None,
                    "attachments": [],
                },
            }
        )
        self.assertEqual(payload["message"], "文件转存失败")
        self.assertEqual(payload["data"]["data"]["status_code"], 200)
        self.assertTrue(payload["result"])
        self.assertEqual(payload["code"], 0)

    def test_request_error_status_500_uses_server_error_message(self):
        payload = self._render_success(
            {
                "data": {
                    "status_code": 500,
                    "result": None,
                    "err_type": "request_error",
                    "message": "connection timeout",
                },
                "tool_type": "api",
            }
        )

        self.assertEqual(payload["message"], "请求异常，联系场景管理员")
        self.assertEqual(payload["data"]["data"]["message"], "connection timeout")

    def test_third_party_http_200_keeps_outer_message_null(self):
        payload = self._render_success(
            {
                "data": {
                    "status_code": 200,
                    "result": {"result": False, "message": "查询结果有误:员工不存在"},
                    "err_type": "none",
                    "message": "",
                },
                "tool_type": "api",
            }
        )

        self.assertIsNone(payload["message"])
        self.assertEqual(payload["data"]["data"]["message"], "")

    def test_non_json_tool_execute_502_uses_generic_message(self):
        payload = self._render_success(
            {
                "data": {
                    "status_code": 502,
                    "result": None,
                    "err_type": "non_json_response",
                    "message": "Bad Gateway",
                },
                "tool_type": "api",
            }
        )

        self.assertEqual(payload["message"], "调用接口错误，请联系场景管理员")
        self.assertEqual(payload["data"]["data"]["message"], "Bad Gateway")

    def test_non_json_tool_execute_500_uses_server_error_message(self):
        payload = self._render_success(
            {
                "data": {
                    "status_code": 500,
                    "result": None,
                    "err_type": "non_json_response",
                    "message": "internal error",
                },
                "tool_type": "api",
            }
        )

        self.assertEqual(payload["message"], "请求异常，联系场景管理员")
        self.assertEqual(payload["data"]["data"]["message"], "internal error")

    def test_success_without_tool_execute_message_keeps_message_null(self):
        payload = self._render_success({"uid": "tool-1", "tool_type": "api"})

        self.assertIsNone(payload["message"])

    def test_params_error_message_is_rendered_as_plain_string(self):
        payload = self._render_error({"params_error": [ErrorDetail("处理套餐不存在", code="invalid")]})

        self.assertEqual(payload["message"], "处理套餐不存在")
        self.assertEqual(payload["errors"], {"params_error": ["处理套餐不存在"]})

    def test_field_error_message_is_rendered_as_plain_string(self):
        payload = self._render_error({"pa_id": [ErrorDetail("处理套餐不存在", code="invalid")]})

        self.assertEqual(payload["message"], "pa_id: 处理套餐不存在")
        self.assertEqual(payload["errors"], {"pa_id": ["处理套餐不存在"]})

    def test_list_error_message_is_rendered_as_plain_string(self):
        payload = self._render_error([ErrorDetail("处理套餐不存在", code="invalid")])

        self.assertEqual(payload["message"], "处理套餐不存在")
        self.assertEqual(payload["errors"], ["处理套餐不存在"])

    def test_poll_empty_or_unsafe_404_falls_back_to_stage_message(self):
        for result in (None, {"message": " "}, {"detail": "<html>private</html>"}):
            payload = self._render_success(
                {
                    "tool_type": "api",
                    "data": {"debug_stage": "poll", "http_status": 404, "result": result, "attachments": []},
                }
            )
            self.assertEqual(payload["message"], "轮询接口返回 404，请检查任务 ID 及轮询地址")
            self.assertTrue(payload["result"])
            self.assertEqual(payload["code"], 0)

    def test_trial_denial_does_not_raise_iam_permission_request(self):
        payload = self._render_success(
            {
                "tool_type": "api",
                "data": {
                    "debug_stage": "submit",
                    "http_status": 403,
                    "result": {"error": {"message": "no access token=hidden"}, "message": "old"},
                },
            }
        )
        self.assertEqual(payload["message"], "no access token=hidden")
        self.assertTrue(payload["result"])
        self.assertEqual(payload["code"], 0)
        denied = self._render_error({"code": "9900403", "message": "no permission", "data": {"apply": True}})
        self.assertFalse(denied["result"])
        self.assertEqual(denied["data"], {"apply": True})

    def test_only_explicit_legacy_failure_envelope_marks_http_success_as_failure(self):
        for result, expected in [
            ({"code": 1, "message": "ok"}, None),
            ({"result": False}, None),
            ({"result": False, "code": 1, "message": "rejected"}, "rejected"),
            ({"error": {"message": "example"}}, None),
        ]:
            payload = self._render_success({"tool_type": "api", "data": {"status_code": 200, "result": result}})
            self.assertEqual(payload["message"], expected)
