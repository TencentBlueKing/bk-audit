# -*- coding: utf-8 -*-
import json
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase
from django.test.utils import override_settings

from api.bk_base.constants import AUTH_DIMENSION_BIZ, UserAuthActionEnum
from api.bk_base.default import (
    CreateFlowNode,
    DatabusCleansPost,
    DeleteFlowNode,
    GetBizsList,
    ProjectDataBatchAdd,
    ProjectDataBatchCheck,
    UpdateFlowNode,
)
from api.bk_base.serializers import (
    GetBizsListReqSerializer,
    GetMineResultTablesReqSerializer,
    ProjectDataBatchAddReqSerializer,
    ProjectDataBatchCheckReqSerializer,
)


def expected_project_id():
    return int(settings.BKBASE_PROJECT_ID)


@override_settings(BKBASE_PROJECT_ID="591")
class TestProjectDataBatchCheckReqSerializer(SimpleTestCase):
    def test_should_fill_default_project_id(self):
        object_id = "mock_rt_7f3a9c2d"
        serializer = ProjectDataBatchCheckReqSerializer(
            data={
                "action_id": UserAuthActionEnum.RT_QUERY,
                "object_ids": [object_id],
            }
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["project_id"], expected_project_id())
        self.assertEqual(serializer.validated_data["action_id"], UserAuthActionEnum.RT_QUERY)


@override_settings(BKBASE_PROJECT_ID="591")
class TestProjectDataBatchAddReqSerializer(SimpleTestCase):
    def test_should_fill_default_project_and_biz_id(self):
        serializer = ProjectDataBatchAddReqSerializer(data={"object_ids": ["11_hltest"]})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["project_id"], expected_project_id())
        self.assertEqual(serializer.validated_data["bk_biz_id"], settings.DEFAULT_BK_BIZ_ID)


class TestGetMineResultTablesReqSerializer(SimpleTestCase):
    def test_should_fill_default_action_and_biz_id(self):
        serializer = GetMineResultTablesReqSerializer(data={"bk_username": "tester"})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["bk_username"], "tester")
        self.assertEqual(serializer.validated_data["action_id"], UserAuthActionEnum.RT_QUERY)
        self.assertEqual(serializer.validated_data["bk_biz_id"], settings.DEFAULT_BK_BIZ_ID)


@override_settings(BKBASE_PROJECT_ID="591")
class TestProjectDataBatchCheckResource(SimpleTestCase):
    @mock.patch.object(ProjectDataBatchCheck, "build_header", return_value={})
    def test_request_should_validate_and_parse_response(self, _mock_build_header):
        resource = ProjectDataBatchCheck()
        permitted_object_id = "mock_rt_7f3a9c2d"
        denied_object_id = "mock_rt_b18e4f6a"
        mock_response = mock.MagicMock()
        mock_response.json.return_value = {
            "result": True,
            "data": {
                "permissions": [permitted_object_id],
                "no_permissions": [denied_object_id],
            },
            "code": "1500200",
            "message": "ok",
            "errors": None,
        }
        mock_response.raise_for_status.return_value = None
        mock_response.request.url = "http://bkbase.test"
        resource.session.request = mock.Mock(return_value=mock_response)

        result = resource.request(
            {
                "action_id": UserAuthActionEnum.RT_QUERY,
                "object_ids": [
                    permitted_object_id,
                    denied_object_id,
                ],
            }
        )

        self.assertEqual(
            result,
            {
                "permissions": [permitted_object_id],
                "no_permissions": [denied_object_id],
            },
        )
        kwargs = resource.session.request.call_args.kwargs
        self.assertTrue(kwargs["url"].endswith(f"/v3/auth/projects/{settings.BKBASE_PROJECT_ID}/data/batch_check/"))
        self.assertEqual(kwargs["json"]["project_id"], expected_project_id())
        self.assertEqual(kwargs["json"]["action_id"], UserAuthActionEnum.RT_QUERY)


@override_settings(BKBASE_PROJECT_ID="591")
class TestProjectDataBatchAddResource(SimpleTestCase):
    @mock.patch.object(ProjectDataBatchAdd, "build_header", return_value={})
    def test_request_should_validate_and_parse_response(self, _mock_build_header):
        resource = ProjectDataBatchAdd()
        mock_response = mock.MagicMock()
        mock_response.json.return_value = {
            "result": True,
            "data": "ok",
            "code": "1500200",
            "message": "ok",
            "errors": None,
        }
        mock_response.raise_for_status.return_value = None
        mock_response.request.url = "http://bkbase.test"
        resource.session.request = mock.Mock(return_value=mock_response)

        result = resource.request({"object_ids": ["11_hltest"]})

        self.assertEqual(result, "ok")
        kwargs = resource.session.request.call_args.kwargs
        self.assertTrue(kwargs["url"].endswith(f"/v3/auth/projects/{settings.BKBASE_PROJECT_ID}/data/batch_add/"))
        self.assertEqual(kwargs["json"]["project_id"], expected_project_id())
        self.assertEqual(kwargs["json"]["bk_biz_id"], settings.DEFAULT_BK_BIZ_ID)
        self.assertEqual(kwargs["json"]["object_ids"], ["11_hltest"])


class TestGetMineResultTablesResource(SimpleTestCase):
    def test_should_disable_platform_authorization(self):
        from api.bk_base.default import GetMineResultTables

        self.assertFalse(GetMineResultTables.platform_authorization)

    @mock.patch("api.bk_base.default.BkBaseResource.build_header", return_value={})
    def test_request_should_validate_and_parse_response(self, _mock_build_header):
        from api.bk_base.default import GetMineResultTables

        resource = GetMineResultTables()
        result_table_id = "mock_rt_a92f4c1e"
        mock_response = mock.MagicMock()
        mock_response.json.return_value = {
            "result": True,
            "data": [
                {
                    "result_table_id": result_table_id,
                    "result_table_name": "mock_rt_name",
                    "bk_biz_id": settings.DEFAULT_BK_BIZ_ID,
                    "project_id": settings.BKBASE_PROJECT_ID,
                }
            ],
            "code": "1500200",
            "message": "ok",
            "errors": None,
        }
        mock_response.raise_for_status.return_value = None
        mock_response.request.url = "http://bkbase.test"
        resource.session.get = mock.Mock(return_value=mock_response)

        result = resource.request({"bk_username": "tester"})

        self.assertEqual(
            result,
            [
                {
                    "result_table_id": result_table_id,
                    "result_table_name": "mock_rt_name",
                    "bk_biz_id": settings.DEFAULT_BK_BIZ_ID,
                    "project_id": settings.BKBASE_PROJECT_ID,
                }
            ],
        )
        kwargs = resource.session.get.call_args.kwargs
        self.assertEqual(kwargs["params"]["bk_username"], "tester")
        self.assertEqual(kwargs["params"]["action_id"], UserAuthActionEnum.RT_QUERY)
        self.assertEqual(kwargs["params"]["bk_biz_id"], settings.DEFAULT_BK_BIZ_ID)
        self.assertTrue(resource.session.get.call_args.args[0].endswith("/v3/meta/result_tables/mine/"))


class TestFlowNodeResource(SimpleTestCase):
    def test_flow_node_write_resources_timeout(self):
        for resource_cls in [CreateFlowNode, UpdateFlowNode, DeleteFlowNode]:
            with self.subTest(resource_cls=resource_cls.__name__):
                self.assertEqual(resource_cls.TIMEOUT, 5 * 60)


class TestGetBizsListReqSerializer(SimpleTestCase):
    def test_should_fill_default_action_and_dimension(self):
        serializer = GetBizsListReqSerializer(data={"bk_username": "tester"})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["bk_username"], "tester")
        self.assertEqual(serializer.validated_data["action_id"], UserAuthActionEnum.RT_QUERY)
        self.assertEqual(serializer.validated_data["dimension"], AUTH_DIMENSION_BIZ)

    def test_should_accept_custom_action_id(self):
        serializer = GetBizsListReqSerializer(
            data={
                "bk_username": "tester",
                "action_id": UserAuthActionEnum.RT_QUERY,
                "dimension": "bk_biz_id",
            }
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["action_id"], UserAuthActionEnum.RT_QUERY)
        self.assertEqual(serializer.validated_data["dimension"], "bk_biz_id")


class TestGetBizsListResource(SimpleTestCase):
    def test_should_disable_platform_authorization(self):
        self.assertFalse(GetBizsList.platform_authorization)

    @mock.patch("api.bk_base.default.BkBaseResource.build_header", return_value={})
    def test_request_should_validate_and_parse_response(self, _mock_build_header):
        resource = GetBizsList()
        mock_response = mock.MagicMock()
        mock_response.json.return_value = {
            "result": True,
            "data": [
                {"bk_biz_id": 1, "bk_biz_name": "蓝鲸"},
                {"bk_biz_id": 2, "bk_biz_name": "测试业务"},
            ],
            "code": "1500200",
            "message": "ok",
            "errors": None,
        }
        mock_response.raise_for_status.return_value = None
        mock_response.request.url = "http://bkbase.test"
        resource.session.get = mock.Mock(return_value=mock_response)

        result = resource.request({"bk_username": "tester"})

        self.assertEqual(
            result,
            [
                {"bk_biz_id": 1, "bk_biz_name": "蓝鲸"},
                {"bk_biz_id": 2, "bk_biz_name": "测试业务"},
            ],
        )
        kwargs = resource.session.get.call_args.kwargs
        self.assertEqual(kwargs["params"]["bk_username"], "tester")
        self.assertEqual(kwargs["params"]["action_id"], UserAuthActionEnum.RT_QUERY)
        self.assertEqual(kwargs["params"]["dimension"], AUTH_DIMENSION_BIZ)
        self.assertTrue(resource.session.get.call_args.args[0].endswith("/v3/auth/users/scope_dimensions/"))


class TestDatabusCleansPostPlatformIdentity(SimpleTestCase):
    @mock.patch("bk_resource.contrib.bk_api.is_backend", return_value=True)
    @mock.patch("blueapps.utils.request_provider.get_local_request", return_value=None)
    def test_http_request_uses_platform_identity_without_login_user(self, _local_request, _is_backend):
        """无登录用户调用即使入参带 admin，HTTP 请求体与鉴权头也必须使用平台账号。"""
        resource = DatabusCleansPost()
        mock_response = mock.MagicMock()
        mock_response.json.return_value = {
            "result": True,
            "data": {"result_table_id": "2_rt_a", "processing_id": "2_proc_a"},
            "code": "1500200",
            "message": "ok",
            "errors": None,
        }
        mock_response.raise_for_status.return_value = None
        mock_response.request.url = "http://bkbase.test"
        resource.session.request = mock.Mock(return_value=mock_response)

        with mock.patch("api.bk_base.default.bk_resource_settings.PLATFORM_AUTH_ENABLED", True), mock.patch(
            "api.bk_base.default.bk_resource_settings.PLATFORM_AUTH_ACCESS_USERNAME", "platform_operator"
        ), mock.patch("api.bk_base.default.bk_resource_settings.PLATFORM_AUTH_ACCESS_TOKEN", None):
            result = resource.request({"bk_biz_id": 2, "raw_data_id": 10, "bk_username": "admin"})

        self.assertEqual(result, {"result_table_id": "2_rt_a", "processing_id": "2_proc_a"})
        kwargs = resource.session.request.call_args.kwargs
        self.assertEqual(kwargs["json"]["bk_username"], "platform_operator")
        self.assertNotEqual(kwargs["json"]["bk_username"], "admin")
        auth = json.loads(kwargs["headers"]["x-bkapi-authorization"])
        self.assertEqual(auth["bk_username"], "platform_operator")
        self.assertNotEqual(auth["bk_username"], "admin")
