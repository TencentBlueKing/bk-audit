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

from unittest import mock
from unittest.mock import Mock
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import ProhibitNullCharactersValidator
from django.test import SimpleTestCase, override_settings

from api.bk_log.serializers import GetCollectorTailLogResponseSerializer
from apps.exceptions import JoinDataPreCheckFailed, SnapshotPreparingException
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig, ResourceType, System
from services.web.databus.collector.resources import ToggleJoinDataResource
from services.web.databus.constants import (
    COLLECTOR_PLUGIN_ID,
    DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY,
    DEFAULT_STORAGE_CONFIG_KEY,
    ContainerCollectorType,
    JoinDataType,
    SnapshotReportStatus,
    SnapshotRunningStatus,
)
from services.web.databus.exceptions import SecurityForbiddenError
from services.web.databus.models import CollectorConfig, CollectorPlugin, Snapshot
from services.web.databus.tasks import start_snapshot
from tests.base import TestCase
from tests.test_databus.collector.constants import (
    API_BK_LOG_GET_COLLECTOR_DATA,
    COLLECTOR_DATA,
    COLLECTOR_ID,
    COLLECTOR_STATUS_RESULT,
    COLLECTOR_STATUS_RESULT_NODATA,
    COLLECTOR_STATUS_RESULT_NORMAL,
    CREATE_API_PUSH_DATA,
    CREATE_API_PUSH_RESP,
    CREATE_BCS_COLLECTOR_API_RESP,
    CREATE_BCS_COLLECTOR_DATA,
    CREATE_BCS_COLLECTOR_RESULT,
    CREATE_COLLECTOR_API_RESP,
    CREATE_COLLECTOR_DATA,
    CREATE_COLLECTOR_ETL_API_RESP,
    CREATE_COLLECTOR_ETL_DATA,
    CREATE_COLLECTOR_RESULT,
    CREATE_DEPLOY_PLAN_RESULT,
    ETL_FIELD_HISTORY_RESULT,
    ETL_PREVIEW_DATA,
    ETL_PREVIEW_RESULT,
    GET_API_PUSH_DATA,
    GET_API_PUSH_RESP,
    GET_BCS_YAML_TEMPLATE_RESULT,
    GET_COLLECTOR_INFO_DATA,
    GET_COLLECTOR_RESULT_DATA,
    PLUGIN_DATA,
    PLUGIN_ID,
    REPLICA_STORAGE_CLUSTER_CONFIG,
    RESOURCE_TYPE_ID,
    RESOURCE_TYPE_SCHEMA,
    STORAGE_CLUSTER_ID,
    STORAGE_LIST,
    SYSTEM_HOST,
    SYSTEM_TOKEN,
    TOGGLE_JOIN_DATA,
    UPDATE_BCS_COLLECTOR_API_RESP,
    UPDATE_BCS_COLLECTOR_DATA,
    UPDATE_BCS_COLLECTOR_RESULT,
    UPDATE_COLLECTOR_API_RESP,
    UPDATE_COLLECTOR_DATA,
    UPDATE_COLLECTOR_RESULT,
    ErrorSessionMock,
    SessionMock,
)


@override_settings(
    BK_IAM_SYSTEM_ID="bk-audit",
    BK_IAM_RESOURCE_API_HOST="https://audit.example.test",
    BK_BACKEND_URL="https://audit.example.test",
)
class TestJoinDataPrecheck(SimpleTestCase):
    def test_all_callbacks_receive_the_same_precheck_and_errors_block_enable(self):
        for system_id, url, status, result in (
            ("bk-audit", "https://audit.example.test/api/v1/iam/resources/", 200, True),
            ("bk-audit", "https://audit.example.test/api/v1/iam/resources/", 200, False),
            ("bk-audit", "https://audit.example.test/api/v1/iam/resources/", 503, True),
            ("bk-audit", "https://external.example.test/api/v1/iam/resources/", 200, None),
            ("bk-audit", "https://audit.example.test/other/callback/", 200, True),
            ("external", "https://audit.example.test/api/v1/iam/resources/", 200, True),
        ):
            with self.subTest(system_id=system_id, url=url, status=status, result=result):
                target = urlsplit(url)
                system = System(
                    system_id=system_id, callback_url=f"{target.scheme}://{target.netloc}", auth_token="test-token"
                )
                resource_type = ResourceType(resource_type_id="ticket_node", path=target.path)
                with (
                    mock.patch.object(System.objects, "get", return_value=system),
                    mock.patch.object(ResourceType.objects, "get", return_value=resource_type),
                    mock.patch("services.web.databus.collector.resources.requests.session") as session,
                ):
                    post = session.return_value.post
                    post.return_value.status_code = status
                    response = {"data": {"results": []}}
                    if result is not None:
                        response["result"] = result
                    post.return_value.json.return_value = response
                    pre_check = ToggleJoinDataResource().pre_check
                    if status == 200 and result is not False:
                        pre_check(system_id, "ticket_node", JoinDataType.ASSET)
                    else:
                        with self.assertRaises(JoinDataPreCheckFailed):
                            pre_check(system_id, "ticket_node", JoinDataType.ASSET)

                request = post.call_args.kwargs
                self.assertEqual(post.call_args.args, (url,))
                self.assertEqual(
                    request["headers"],
                    {"Authorization": system.base64_token, "X-Bk-Audit-Resource-Precheck": "1"},
                )
                self.assertEqual(request["timeout"], 30)
                self.assertEqual(request["json"]["type"], "ticket_node")
                self.assertEqual(request["json"]["method"], "fetch_instance_list")
                self.assertEqual(request["json"]["filter"]["start_time"], 0)
                self.assertGreater(request["json"]["filter"]["end_time"], 0)
                self.assertEqual(request["json"]["page"], {"offset": 0, "limit": 1})


class CollectorTest(TestCase):
    """
    Test BkLog Collector
    """

    def setUp(self) -> None:
        super().setUp()
        self.collector = CollectorConfig.objects.create(**COLLECTOR_DATA)
        CollectorPlugin.objects.create(**PLUGIN_DATA)
        System.objects.create(
            instance_id=self.system_id,
            namespace=self.namespace,
            provider_config={"host": SYSTEM_HOST, "token": SYSTEM_TOKEN},
            callback_url=SYSTEM_HOST,
            auth_token=SYSTEM_TOKEN,
            created_by="admin",
            updated_by="admin",
        )
        ResourceType.objects.create(
            system_id=self.system_id,
            resource_type_id=RESOURCE_TYPE_ID,
            sensitivity=0,
            version=0,
            provider_config={"path": ""},
            path="",
        )
        GlobalMetaConfig.set(
            COLLECTOR_PLUGIN_ID,
            PLUGIN_ID,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=self.namespace,
        )
        GlobalMetaConfig.set(
            DEFAULT_STORAGE_CONFIG_KEY,
            STORAGE_CLUSTER_ID,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=self.namespace,
        )
        GlobalMetaConfig.set(
            DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY,
            REPLICA_STORAGE_CLUSTER_CONFIG,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=self.namespace,
        )
        # 避免测试触发 Celery broker（Redis）连接
        self._create_api_push_etl_delay_patch = mock.patch(
            "databus.collector.resources.create_api_push_etl.delay",
            mock.Mock(),
        )
        self._create_api_push_etl_delay_patch.start()

    def tearDown(self) -> None:
        self._create_api_push_etl_delay_patch.stop()
        super().tearDown()

    def test_get_collectors(self):
        """GetCollectorsResource"""
        result = self.resource.databus.collector.get_collectors(system_id=self.system_id)
        self.assertEqual(dict(result[0]), GET_COLLECTOR_RESULT_DATA)

    def test_get_collector(self):
        """GetCollectorResource"""
        result = self.resource.databus.collector.get_collector(collector_config_id=self.collector.collector_config_id)
        self.assertEqual(dict(result), GET_COLLECTOR_RESULT_DATA)

    @mock.patch(
        "databus.collector.resources.api.bk_log.get_collector",
        mock.Mock(return_value=API_BK_LOG_GET_COLLECTOR_DATA),
    )
    def test_get_collector_info(self):
        """GetCollectorInfoResource"""
        result = self.resource.databus.collector.get_collector_info(
            collector_config_id=self.collector.collector_config_id
        )
        self.assertEqual(dict(result), GET_COLLECTOR_INFO_DATA)

    @mock.patch(
        "databus.collector.resources.api.bk_log.create_collector",
        mock.Mock(return_value=CREATE_COLLECTOR_API_RESP),
    )
    def test_create_collector(self):
        """CreateCollectorResource"""
        result = self.resource.databus.collector.create_collector(**CREATE_COLLECTOR_DATA)
        result.pop("id", None)
        self.assertEqual(result, CREATE_COLLECTOR_RESULT)

    @mock.patch(
        "databus.collector.resources.api.bk_log.update_collector",
        mock.Mock(return_value=UPDATE_COLLECTOR_API_RESP),
    )
    def test_update_collector(self):
        """UpdateCollectorResource"""
        result = self.resource.databus.collector.update_collector(**UPDATE_COLLECTOR_DATA)
        result.pop("id", None)
        self.assertEqual(result, UPDATE_COLLECTOR_RESULT)

    def test_target_node_supplier_id_on_create_and_update(self):
        nodes = [
            {"id": 1, "bk_supplier_id": None},
            {"id": 2},
            {"id": 3, "bk_supplier_id": 0},
            {"id": 4, "bk_supplier_id": "42"},
        ]
        expected = [{"id": 1}, {"id": 2}, {"id": 3, "bk_supplier_id": "0"}, {"id": 4, "bk_supplier_id": "42"}]

        with mock.patch(
            "databus.collector.resources.api.bk_log.create_collector", return_value=CREATE_COLLECTOR_API_RESP
        ) as create:
            self.resource.databus.collector.create_collector(**{**CREATE_COLLECTOR_DATA, "target_nodes": nodes})
            self.assertEqual(create.call_args.args[0]["target_nodes"], expected)

        with mock.patch(
            "databus.collector.resources.api.bk_log.update_collector", return_value=UPDATE_COLLECTOR_API_RESP
        ) as update:
            self.resource.databus.collector.update_collector(**{**UPDATE_COLLECTOR_DATA, "target_nodes": nodes})
            self.assertEqual(update.call_args.kwargs["target_nodes"], expected)

    def test_get_bcs_yaml_template(self):
        """GetBcsYamlTemplateResource"""
        result = self.resource.databus.collector.get_bcs_yaml_template(
            log_config_type=ContainerCollectorType.CONTAINER.value
        )
        self.assertEqual(result, GET_BCS_YAML_TEMPLATE_RESULT)

    @mock.patch(
        "databus.collector.resources.api.bk_log.create_collector_normal",
        mock.Mock(return_value=CREATE_BCS_COLLECTOR_API_RESP),
    )
    def test_create_bcs_collector(self):
        """CreateBcsCollectorResource"""
        result = self.resource.databus.collector.create_bcs_collector(**CREATE_BCS_COLLECTOR_DATA)
        result.pop("id", None)
        self.assertEqual(result, CREATE_BCS_COLLECTOR_RESULT)

    @mock.patch(
        "databus.collector.resources.api.bk_log.update_collector_normal",
        mock.Mock(return_value=UPDATE_BCS_COLLECTOR_API_RESP),
    )
    def test_update_bcs_collector(self):
        """UpdateBcsCollectorResource"""
        result = self.resource.databus.collector.update_bcs_collector(**UPDATE_BCS_COLLECTOR_DATA)
        result.pop("id", None)
        self.assertEqual(result, UPDATE_BCS_COLLECTOR_RESULT)

    @mock.patch("databus.collector.resources.api.bk_log.stop_subscription", mock.Mock())
    def test_delete_collector(self):
        """DeleteCollectorResource"""
        self.resource.databus.collector.delete_collector(collector_config_id=self.collector.collector_config_id)
        with self.assertRaises(CollectorConfig.DoesNotExist):
            CollectorConfig.objects.get(collector_config_id=self.collector.collector_config_id)

    def test_system_collectors_status(self):
        """SystemCollectorsStatusResource"""
        # NoData
        result = self.resource.databus.collector.system_collectors_status(
            namespace=self.namespace, system_id=self.system_id
        )
        self.assertEqual(result, COLLECTOR_STATUS_RESULT)
        # NoCollector
        result = self.resource.databus.collector.system_collectors_status(
            namespace=self.namespace, system_id=self.system_id + "test"
        )
        self.assertEqual(result, COLLECTOR_STATUS_RESULT_NODATA)
        # Normal
        CollectorConfig.objects.all().update(tail_log_time="2022-01-01 00:00:00")
        result = self.resource.databus.collector.system_collectors_status(
            namespace=self.namespace, system_id=self.system_id
        )
        self.assertEqual(result, COLLECTOR_STATUS_RESULT_NORMAL)

    def test_bulk_system_collectors_status(self):
        """BulkSystemCollectorsStatusResource"""
        result = self.resource.databus.collector.bulk_system_collectors_status(
            namespace=self.namespace, system_ids=[self.system_id]
        )
        self.assertEqual(result, {self.system_id: COLLECTOR_STATUS_RESULT})

    @mock.patch("databus.storage.resources.api.bk_log.get_storages", mock.Mock(return_value=STORAGE_LIST))
    @mock.patch(
        "bk_resource.api.bk_base.databus_cleans_post",
        mock.Mock(return_value=CREATE_COLLECTOR_ETL_API_RESP),
    )
    @mock.patch("bk_resource.api.bk_base.databus_tasks_post", mock.Mock())
    @mock.patch("bk_resource.api.bk_base.databus_storages_post", mock.Mock())
    def test_collector_etl(self):
        """CollectorEtlResource"""
        self.resource.databus.collector.collector_etl(**CREATE_COLLECTOR_ETL_DATA)

    @mock.patch("databus.storage.resources.api.bk_log.get_storages", mock.Mock(return_value=STORAGE_LIST))
    @mock.patch(
        "bk_resource.api.bk_base.databus_cleans_post",
        mock.Mock(return_value=CREATE_COLLECTOR_ETL_API_RESP),
    )
    @mock.patch("bk_resource.api.bk_base.databus_tasks_post", mock.Mock())
    @mock.patch("bk_resource.api.bk_base.databus_storages_post", mock.Mock())
    def test_collector_etl_does_not_join_asset_snapshot(self):
        """资产快照不能作为日志清洗的通用关联结果表。"""
        Snapshot.objects.create(
            system_id=self.system_id,
            resource_type_id=RESOURCE_TYPE_ID,
            join_data_type=JoinDataType.ASSET.value,
            bkbase_table_id="2_asset_bk_audit_system",
        )

        self.resource.databus.collector.collector_etl(**CREATE_COLLECTOR_ETL_DATA)

        self.collector.refresh_from_db()
        self.assertIsNone(self.collector.join_data_rt)

    @mock.patch("databus.storage.resources.api.bk_log.get_storages", mock.Mock(return_value=STORAGE_LIST))
    @mock.patch(
        "bk_resource.api.bk_base.databus_cleans_post",
        mock.Mock(return_value=CREATE_COLLECTOR_ETL_API_RESP),
    )
    @mock.patch("bk_resource.api.bk_base.databus_tasks_post", mock.Mock())
    @mock.patch("bk_resource.api.bk_base.databus_storages_post", mock.Mock())
    def test_collector_etl_joins_basic_snapshot(self):
        """日志清洗仅自动关联当前系统的通用关联结果表。"""
        Snapshot.objects.create(
            system_id=self.system_id,
            resource_type_id=RESOURCE_TYPE_ID,
            join_data_type=JoinDataType.BASIC.value,
            bkbase_table_id="2_bkaudit_bk_audit_system",
        )

        self.resource.databus.collector.collector_etl(**CREATE_COLLECTOR_ETL_DATA)

        self.collector.refresh_from_db()
        expected_rt = f"{settings.DEFAULT_BK_BIZ_ID}_bkaudit_bk_audit_system"
        self.assertEqual(self.collector.join_data_rt, expected_rt)

    def test_etl_preview(self):
        """EtlPreviewResource"""
        result = self.resource.databus.collector.etl_preview(**ETL_PREVIEW_DATA)
        self.assertEqual(result, ETL_PREVIEW_RESULT)

    @mock.patch("databus.collector.resources.requests.session", SessionMock())
    def test_toggle_join_data(self):
        """ToggleJoinDataResource"""
        self.resource.databus.collector.toggle_join_data(**TOGGLE_JOIN_DATA)
        with self.assertRaises(SnapshotPreparingException):
            self.resource.databus.collector.toggle_join_data(**TOGGLE_JOIN_DATA)

    @mock.patch("databus.collector.resources.requests.session", SessionMock())
    @mock.patch("bk_resource.api.bk_base.stop_collector", mock.Mock())
    def test_toggle_join_data_stop(self):
        """ToggleJoinDataResource"""
        self.resource.databus.collector.toggle_join_data(**{**TOGGLE_JOIN_DATA})
        s = Snapshot.objects.get(system_id=self.system_id, resource_type_id=RESOURCE_TYPE_ID)
        s.status = SnapshotRunningStatus.RUNNING
        s.save()
        self.resource.databus.collector.toggle_join_data(**{**TOGGLE_JOIN_DATA, "is_enabled": False})

    def test_toggle_join_data_check_failed(self):
        """ToggleJoinDataResource"""
        with self.assertRaises(JoinDataPreCheckFailed):
            self.resource.databus.collector.toggle_join_data(**TOGGLE_JOIN_DATA)

    @mock.patch("databus.collector.resources.requests.session", ErrorSessionMock())
    def test_toggle_join_data_check_status_failed(self):
        """ToggleJoinDataResource"""
        with self.assertRaises(JoinDataPreCheckFailed):
            self.resource.databus.collector.toggle_join_data(**TOGGLE_JOIN_DATA)

    def test_etl_field_history(self):
        """EtlFieldHistory"""
        result = self.resource.databus.collector.etl_field_history(collector_config_id=COLLECTOR_ID)
        self.assertEqual(result, ETL_FIELD_HISTORY_RESULT)

    def test_bulk_system_snapshots_status_no_snapshot(self):
        """Test BulkSystemSnapshotsStatusResource with no snapshot"""
        result = self.resource.databus.collector.bulk_system_snapshots_status(
            namespace=self.namespace, system_ids=[self.system_id]
        )
        self.assertEqual(result[self.system_id]["status"], SnapshotReportStatus.UNSET.value)

    def test_bulk_system_snapshots_status_normal(self):
        """Test BulkSystemSnapshotsStatusResource with normal snapshot"""
        Snapshot.objects.create(
            system_id=self.system_id,
            resource_type_id=RESOURCE_TYPE_ID,
            status=SnapshotRunningStatus.RUNNING.value,
        )
        result = self.resource.databus.collector.bulk_system_snapshots_status(
            namespace=self.namespace, system_ids=[self.system_id]
        )
        self.assertEqual(result[self.system_id]["status"], SnapshotReportStatus.NORMAL.value)

    def test_bulk_system_snapshots_status_abnormal(self):
        """Test BulkSystemSnapshotsStatusResource with failed snapshot"""
        Snapshot.objects.create(
            system_id=self.system_id,
            resource_type_id=RESOURCE_TYPE_ID,
            status=SnapshotRunningStatus.FAILED.value,
        )
        result = self.resource.databus.collector.bulk_system_snapshots_status(
            namespace=self.namespace, system_ids=[self.system_id]
        )
        self.assertEqual(result[self.system_id]["status"], SnapshotReportStatus.ABNORMAL.value)

    @mock.patch("databus.collector.resources.requests.session", SessionMock())
    @mock.patch(
        "bk_resource.api.bk_base.create_deploy_plan",
        Mock(return_value=CREATE_DEPLOY_PLAN_RESULT),
    )
    @mock.patch(
        "bk_resource.api.bk_base.databus_cleans_post",
        mock.Mock(return_value=CREATE_COLLECTOR_ETL_API_RESP),
    )
    @mock.patch("bk_resource.api.bk_base.databus_tasks_post", mock.Mock())
    @mock.patch("bk_resource.api.bk_base.databus_storages_post", mock.Mock())
    @mock.patch("bk_resource.api.bk_base.databus_storages_put", mock.Mock())
    @mock.patch(
        "databus.collector.snapshot.join.etl_storage.resource.meta.resource_type_schema",
        mock.Mock(return_value=RESOURCE_TYPE_SCHEMA),
    )
    def test_start_snapshot(self):
        """StartSnapshotResource"""
        self.resource.databus.collector.toggle_join_data(**{**TOGGLE_JOIN_DATA})
        start_snapshot.__wrapped__.__wrapped__()
        s = Snapshot.objects.get(system_id=self.system_id, resource_type_id=RESOURCE_TYPE_ID)
        self.assertEqual(s.status, SnapshotRunningStatus.RUNNING)
        s = System.objects.get(system_id=self.system_id)
        s.callback_url = "ftp://example.com"
        s.save()
        with self.assertRaises(SecurityForbiddenError):
            self.resource.databus.collector.toggle_join_data(**{**TOGGLE_JOIN_DATA, "is_enabled": True})
        s = System.objects.get(system_id=self.system_id)
        s.callback_url = "http://example.com:7001"
        s.save()
        with self.assertRaises(SecurityForbiddenError):
            self.resource.databus.collector.toggle_join_data(**{**TOGGLE_JOIN_DATA, "is_enabled": True})

    def __create_api_push(self):
        with mock.patch("databus.collector.resources.create_api_push_etl.delay", mock.Mock()):
            create_result = self.resource.databus.collector.create_api_push(**CREATE_API_PUSH_DATA)
        return create_result

    @mock.patch(
        "databus.collector.resources.api.bk_log.create_api_push",
        mock.Mock(return_value=CREATE_API_PUSH_RESP),
    )
    def test_create_api_push(self):
        """CreateAPIPushResource"""
        result = self.__create_api_push()
        self.assertIsNotNone(result.get("collector_config_id"))

    @mock.patch(
        "databus.collector.resources.api.bk_log.get_report_token",
        mock.Mock(return_value=GET_API_PUSH_RESP),
    )
    def test_get_api_push(self):
        """GetAPIPushResource"""
        self.test_create_api_push()

        search_result = self.resource.databus.collector.get_api_push(**GET_API_PUSH_DATA)
        self.assertEqual(search_result.get("token"), GET_API_PUSH_RESP.get("bk_data_token"))
        self.assertEqual(
            list(search_result.keys()),
            ['token', 'collector_config_id', 'bk_data_id', 'collector_config_name', 'collector_config_name_en'],
        )

    @mock.patch(
        "databus.collector.resources.api.bk_log.create_api_push",
        mock.Mock(return_value=CREATE_API_PUSH_RESP),
    )
    def test_create_api_push_idempotent(self):
        """
        CreateAPIPushResource 幂等性测试
        测试重复创建API Push时的行为，应该返回已存在的配置而不是创建新的
        """
        # 第一次创建
        result1 = self.__create_api_push()
        collector_config_id = result1.get("collector_config_id")
        self.assertIsNotNone(collector_config_id)

        # 第二次创建（相同参数），应该返回已存在的配置
        result2 = self.__create_api_push()
        self.assertEqual(result2.get("collector_config_id"), collector_config_id)

    @mock.patch(
        "databus.collector.resources.api.bk_log.create_api_push",
        mock.Mock(return_value={"bk_data_id": None, "collector_config_id": COLLECTOR_ID + 2}),
    )
    def test_create_api_push_with_custom_name(self):
        """
        CreateAPIPushResource 自定义名称测试
        测试使用 custom_collector_config_name 参数创建API Push
        """
        custom_name = "自定义采集器名称"
        request_data = {
            "namespace": settings.DEFAULT_NAMESPACE,
            "system_id": COLLECTOR_DATA.get("system_id"),
            "custom_collector_config_name": custom_name,
        }
        with mock.patch("databus.collector.resources.create_api_push_etl.delay", mock.Mock()):
            result = self.resource.databus.collector.create_api_push(**request_data)
        self.assertIsNotNone(result.get("collector_config_id"))

        # 验证自定义名称已被保存到英文名字段
        collector = CollectorConfig.objects.get(collector_config_id=result.get("collector_config_id"))
        self.assertEqual(collector.collector_config_name_en, custom_name)

    def test_null_char_allowed_in_collector_log_data(self):
        """
        验证NullCharAllowedCharField允许null字符
        """

        # 构造包含null字符的测试数据
        test_data = {
            "origin": {
                "datetime": "2023-01-01 00:00:00",
                "items": [{"data": "a\x00b", "iterationindex": 1}],
            }
        }

        # 验证序列化器可以正常处理包含null字符的数据
        serializer = GetCollectorTailLogResponseSerializer(data=test_data)
        self.assertTrue(serializer.is_valid(), f"Serializer validation failed: {serializer.errors}")

        # 验证数据被正确反序列化
        validated_data = serializer.validated_data
        self.assertEqual(validated_data["origin"]["items"][0]["data"], "a\x00b")

    def test_normal_char_field_rejects_null_char(self):
        """
        对比测试：验证ProhibitNullCharactersValidator会拒绝null字符
        """

        # 直接测试ProhibitNullCharactersValidator
        validator = ProhibitNullCharactersValidator()

        # 测试包含null字符的字符串应该抛出ValidationError
        with self.assertRaises(ValidationError):
            validator("a\x00b")

        # 测试普通字符串应该通过验证
        try:
            validator("normal string")
        except ValidationError:
            self.fail("ProhibitNullCharactersValidator should accept normal strings")
