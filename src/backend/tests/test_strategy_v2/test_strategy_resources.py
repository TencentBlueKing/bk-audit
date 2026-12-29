# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
"""
import datetime
from types import SimpleNamespace
from unittest import mock

from bk_resource.exceptions import APIRequestError, ValidateException
from django.core.cache import cache, caches
from django.test import SimpleTestCase, override_settings
from iam.eval.constants import KEYWORD_BK_IAM_PATH
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from api.bk_base_v4.default import ResultTableInfo
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig, Tag
from apps.meta.utils.fields import EXTEND_DATA, SNAPSHOT_USER_INFO
from apps.permission.handlers.resource_types import ResourceEnum
from core.exception_handler import exception_handler
from core.observability import start_observation_span
from services.web.databus.constants import COLLECTOR_PLUGIN_ID
from services.web.databus.models import CollectorPlugin
from services.web.scene.constants import (
    BindingType,
    ResourceVisibilityType,
    SceneStatus,
)
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.strategy_v2.constants import (
    HAS_UPDATE_TAG_ID,
    HAS_UPDATE_TAG_NAME,
    StrategySource,
    StrategyStatusChoices,
    StrategyType,
)
from services.web.strategy_v2.models import LinkTable, Strategy, StrategyTag
from services.web.strategy_v2.resources import (
    BulkGetRTFields,
    GetRTFields,
    GetRTLastData,
    GetRTMeta,
    ListStrategyFields,
    ListTables,
)
from services.web.strategy_v2.serializers import ListStrategyAllRequestSerializer
from tests.base import TestCase


@override_settings(BKBASE_API_VERSION="v4")
class RTFieldsRequestTest(SimpleTestCase):
    @mock.patch.object(GlobalMetaConfig, "get", return_value=None)
    @mock.patch("services.web.strategy_v2.resources.bkbase_metadata.get_rt_fields")
    def test_missing_table_returns_bad_request_for_single_and_bulk(self, get_fields, get_config):
        def lookup(result_table_id):
            if result_table_id == "11_missing":
                response = mock.Mock(status_code=200, history=[])
                response.json.return_value = {
                    "result": False,
                    "code": "1558025",
                    "data": "Resource not found.",
                    "message": "资源不存在.",
                }
                return ResultTableInfo().parse_response(response)
            return []

        get_fields.side_effect = lookup
        for resource, params in (
            (GetRTFields(), {"table_id": "11_missing"}),
            (BulkGetRTFields(), {"table_ids": "11_event,11_missing"}),
        ):
            with self.subTest(params=params), self.assertRaises(ValidateException) as error:
                resource.request(params)
            response = exception_handler(error.exception, {})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.data["code"], 107)
            self.assertIn("重新选择", response.data["message"])
            self.assertNotIn("11_missing", response.data["message"])
        get_config.assert_called_once()

    @mock.patch("services.web.strategy_v2.resources.bkbase_metadata.get_rt_fields")
    def test_missing_binding_and_other_upstream_errors(self, get_fields):
        missing = {"result": False, "code": "1500102", "data": {"err": "resource not exists"}}
        get_fields.side_effect = APIRequestError(result=missing.copy())
        with self.assertRaises(ValidateException):
            GetRTFields().request({"table_id": "11_event"})
        for version, status, payload in (
            ("v4", 403, missing),
            ("v4", 404, missing),
            ("v4", 500, missing),
            ("v4", 200, {"result": False, "code": "1558025"}),
            ("v4", 200, {"result": False, "code": "1500102", "data": {"err": "invalid"}}),
            ("v3", 200, missing),
        ):
            error = APIRequestError(result=payload.copy())
            error.http_status = status
            get_fields.side_effect = error
            with self.subTest(version=version, status=status, payload=payload), override_settings(
                BKBASE_API_VERSION=version
            ), self.assertRaises(APIRequestError) as caught:
                GetRTFields().request({"table_id": "11_event"})
            self.assertIs(caught.exception, error)

    @mock.patch("services.web.strategy_v2.resources.enhance_rt_fields", return_value=[])
    @mock.patch("services.web.strategy_v2.resources.bkbase_metadata.get_rt_fields", return_value=[])
    def test_invalid_table_id_rejected_before_metadata_lookup(self, get_fields, enhance):
        for table_id in ("BizRt__11_event", "11_event、11_other", "11_", "event"):
            with self.subTest(table_id=table_id), self.assertRaises(ValidateException) as error:
                GetRTFields().request({"table_id": table_id})
            response = exception_handler(error.exception, {})
            self.assertEqual(response.status_code, 400)
            self.assertIn("业务ID_表名", response.data["message"])
            self.assertNotIn(table_id, response.data["message"])
        get_fields.assert_not_called()
        enhance.assert_not_called()

    @mock.patch("services.web.strategy_v2.resources.resource.strategy_v2.get_rt_fields.bulk_request", return_value=[])
    def test_bulk_rejects_invalid_member_before_dispatch(self, bulk_request):
        for table_ids in ("11_event,BizRt__11_other", "11_event,,11_other"):
            with self.subTest(table_ids=table_ids), self.assertRaises(ValidateException):
                BulkGetRTFields().request({"table_ids": table_ids})
        bulk_request.assert_not_called()

    @mock.patch(
        "services.web.strategy_v2.resources.resource.strategy_v2.get_rt_fields.bulk_request", return_value=[[], []]
    )
    def test_bulk_keeps_first_occurrence_order(self, bulk_request):
        result = BulkGetRTFields().request({"table_ids": "11_B,11_a_2,11_B"})
        bulk_request.assert_called_once_with([{"table_id": "11_B"}, {"table_id": "11_a_2"}])
        self.assertEqual(result, [{"table_id": "11_B", "fields": []}, {"table_id": "11_a_2", "fields": []}])

    @mock.patch("services.web.strategy_v2.resources.enhance_rt_fields", return_value=[])
    @mock.patch("services.web.strategy_v2.resources.bkbase_metadata.get_rt_fields", return_value=[])
    def test_valid_ids_pass_through_unchanged(self, get_fields, enhance):
        for version, table_id in (("v4", "11_event_2"), ("v3", "legacy_rt")):
            with self.subTest(version=version), override_settings(BKBASE_API_VERSION=version):
                self.assertEqual(GetRTFields().request({"table_id": table_id}), [])
                get_fields.assert_called_with(result_table_id=table_id)
                enhance.assert_called_with([], table_id)


class StrategyResourcesTest(TestCase):
    def setUp(self):
        super().setUp()
        self.scene = Scene.objects.create(name="test-scene", status=SceneStatus.ENABLED)
        self.strategy = Strategy.objects.create(
            namespace=self.namespace,
            strategy_name="example",
            strategy_type=StrategyType.MODEL.value,
        )
        self.collector_plugin = CollectorPlugin.objects.create(
            namespace=self.namespace,
            collector_plugin_id=321,
            collector_plugin_name="Default Collector",
            collector_plugin_name_en="default_collector",
            bkdata_biz_id=1,
            table_id=1,
            index_set_id=1,
        )
        GlobalMetaConfig.set(
            COLLECTOR_PLUGIN_ID,
            self.collector_plugin.collector_plugin_id,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=self.namespace,
        )

    def test_list_link_table_all_filters_by_scene(self):
        scene_2 = Scene.objects.create(name="scene-2", status=SceneStatus.ENABLED)
        link_table = LinkTable.objects.create(namespace=self.namespace, uid="lt_1", version=1, name="LT-1", config={})
        binding = ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.LINK_TABLE,
            resource_id=link_table.uid,
            binding_type=BindingType.SCENE_BINDING,
        )
        ResourceBindingScene.objects.create(binding=binding, scene_id=self.scene.scene_id)

        scene_1_result = self.resource.strategy_v2.list_link_table_all(scene_id=self.scene.scene_id)
        scene_2_result = self.resource.strategy_v2.list_link_table_all(scene_id=scene_2.scene_id)

        self.assertEqual([item["uid"] for item in scene_1_result], [link_table.uid])
        self.assertEqual(list(scene_2_result), [])

    def test_strategy_batch_create_instance_includes_iam_path(self):
        ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.STRATEGY,
            resource_id=str(self.strategy.strategy_id),
            binding_type=BindingType.SCENE_BINDING,
        ).binding_scenes.create(scene_id=self.scene.scene_id)

        resources = ResourceEnum.STRATEGY.batch_create_instance([self.strategy.strategy_id])

        self.assertEqual(resources[0][0].attribute[KEYWORD_BK_IAM_PATH], f"/scene,{self.scene.scene_id}/")

    def test_link_table_batch_create_instance_includes_iam_path(self):
        link_table = LinkTable.objects.create(namespace=self.namespace, uid="lt_1", version=1, name="LT-1", config={})
        ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.LINK_TABLE,
            resource_id=link_table.uid,
            binding_type=BindingType.SCENE_BINDING,
        ).binding_scenes.create(scene_id=self.scene.scene_id)

        resources = ResourceEnum.LINK_TABLE.batch_create_instance([link_table.uid])

        self.assertEqual(resources[0][0].attribute[KEYWORD_BK_IAM_PATH], f"/scene,{self.scene.scene_id}/")

    def test_list_strategy_all_request_serializer_accepts_optional_scene_id(self):
        serializer = ListStrategyAllRequestSerializer()

        self.assertIn("scope_type", serializer.fields)
        self.assertIn("scope_id", serializer.fields)
        self.assertFalse(serializer.fields["scope_type"].required)
        self.assertFalse(serializer.fields["scope_id"].required)

    def test_list_strategy_all_filters_by_scene(self):
        scene_2 = Scene.objects.create(name="scene-2", status=SceneStatus.ENABLED)
        strategy_2 = Strategy.objects.create(
            namespace=self.namespace,
            strategy_name="other-scene-strategy",
            strategy_type=StrategyType.MODEL.value,
        )
        ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.STRATEGY,
            resource_id=str(self.strategy.strategy_id),
            binding_type=BindingType.SCENE_BINDING,
        ).binding_scenes.create(scene_id=self.scene.scene_id)
        ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.STRATEGY,
            resource_id=str(strategy_2.strategy_id),
            binding_type=BindingType.SCENE_BINDING,
        ).binding_scenes.create(scene_id=scene_2.scene_id)

        result = self.resource.strategy_v2.list_strategy_all(scope_type="scene", scope_id=str(self.scene.scene_id))

        self.assertEqual(
            result,
            [
                {
                    "label": self.strategy.strategy_name,
                    "value": self.strategy.strategy_id,
                    "status": self.strategy.status,
                }
            ],
        )

    def test_list_strategy_all_returns_all_user_strategies_without_scene_id(self):
        Strategy.objects.create(
            namespace=self.namespace,
            strategy_name="another-user-strategy",
            strategy_type=StrategyType.MODEL.value,
        )
        Strategy.objects.create(
            namespace=self.namespace,
            strategy_name="system-strategy",
            strategy_type=StrategyType.MODEL.value,
            source=StrategySource.SYSTEM,
        )

        # 传 binding_type=PLATFORM_BINDING，仅返回平台级策略（需要创建 ResourceBinding）
        result = self.resource.strategy_v2.list_strategy_all(binding_type=BindingType.PLATFORM_BINDING)

        # 未创建 PLATFORM_BINDING 资源，应返回空列表
        self.assertEqual(result, [])

    @mock.patch("services.web.strategy_v2.resources.get_local_request")
    @mock.patch("services.web.strategy_v2.resources.ActionPermission")
    @mock.patch.object(ListStrategyFields, "load_action_fields")
    def test_list_strategy_fields_sort_and_permission(
        self,
        mock_load_action_fields,
        mock_action_permission,
        mock_get_local_request,
    ):
        mock_load_action_fields.return_value = [
            {"field_name": "b_field", "priority_index": 0},
            {"field_name": "a_field", "priority_index": 1},
        ]
        mock_action_permission.return_value.has_permission.return_value = True
        mock_get_local_request.return_value = SimpleNamespace(
            COOKIES={"bk_token": "fake"},
            user=SimpleNamespace(username="tester"),
        )

        result = ListStrategyFields().perform_request(
            {
                "namespace": self.namespace,
                "system_id": "bk_a",
                "action_id": "view",
            }
        )

        self.assertEqual(
            result,
            [
                {"field_name": "a_field", "priority_index": 1},
                {"field_name": "b_field", "priority_index": 0},
            ],
        )
        mock_load_action_fields.assert_called_once()

    @mock.patch("services.web.strategy_v2.resources.get_local_request")
    @mock.patch("services.web.strategy_v2.resources.ActionPermission")
    @mock.patch.object(ListStrategyFields, "load_action_fields")
    @mock.patch.object(ListStrategyFields, "load_public_fields")
    def test_list_strategy_fields_permission_denied(
        self,
        mock_load_public_fields,
        mock_load_action_fields,
        mock_action_permission,
        mock_get_local_request,
    ):
        mock_action_permission.return_value.has_permission.return_value = False
        mock_get_local_request.return_value = SimpleNamespace(
            COOKIES={"bk_token": "fake"},
            user=SimpleNamespace(username="tester"),
        )
        result = ListStrategyFields().perform_request({"namespace": self.namespace})
        self.assertEqual(result, [])
        mock_load_action_fields.assert_not_called()
        mock_load_public_fields.assert_not_called()

    @mock.patch("services.web.strategy_v2.resources.FeatureHandler")
    @mock.patch("services.web.strategy_v2.resources.resource.query.search_all")
    def test_load_action_fields_uses_search_all(self, mock_search_all, mock_feature_handler):
        mock_feature_handler.return_value.check.return_value = False
        mock_search_all.return_value = {"results": [{"extend_data": {"target": "value"}}]}

        data = ListStrategyFields.load_action_fields(self.namespace, "bk_a", "view")

        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["field_name"], f"{EXTEND_DATA.field_name}.target")

    @mock.patch("services.web.strategy_v2.resources.FeatureHandler")
    @mock.patch("services.web.strategy_v2.resources.resource.query.collector_search_all")
    def test_load_action_fields_uses_collector_when_doris_enabled(self, mock_collector_search, mock_feature_handler):
        mock_feature_handler.return_value.check.return_value = True
        mock_collector_search.return_value = {"results": [{"extend_data": {"target": "value"}}]}

        data = ListStrategyFields.load_action_fields(self.namespace, "bk_a", "view")

        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["field_name"], f"{EXTEND_DATA.field_name}.target")

    @override_settings(SNAPSHOT_USERINFO_RESOURCE_URL="https://snapshot.example.com")
    @mock.patch("services.web.strategy_v2.resources.api.user_manage.get_snapshot_schema")
    def test_load_public_fields_append_snapshot_schema(self, mock_get_schema):
        mock_get_schema.return_value = {"email": {"description": "邮箱", "type": "string"}}
        fields = ListStrategyFields().load_public_fields()
        snapshot_fields = [field for field in fields if field["field_name"] == f"{SNAPSHOT_USER_INFO.field_name}.email"]
        self.assertTrue(snapshot_fields)

    @mock.patch("strategy_v2.resources.resource.strategy_v2.list_has_update_strategy")
    def test_list_strategy_tags_contains_aggregated_counts(self, mock_list_updates):
        mock_list_updates.return_value = [self.strategy]
        tag = Tag.objects.create(tag_name="Beta")
        StrategyTag.objects.create(strategy=self.strategy, tag=tag)
        binding = ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.STRATEGY,
            resource_id=str(self.strategy.strategy_id),
            binding_type=BindingType.SCENE_BINDING,
        )
        ResourceBindingScene.objects.create(binding=binding, scene_id=self.scene.scene_id)

        tags = self.resource.strategy_v2.list_strategy_tags(scene_id=self.scene.scene_id)

        self.assertEqual(tags[0]["tag_id"], HAS_UPDATE_TAG_ID)
        self.assertEqual(tags[0]["strategy_count"], len(mock_list_updates.return_value))
        tag_entry = next(item for item in tags if str(item.get("tag_id")) == str(tag.tag_id))
        self.assertEqual(tag_entry["tag_name"], tag.tag_name)
        self.assertEqual(tag_entry["strategy_count"], 1)
        self.assertEqual(tags[0]["tag_name"], str(HAS_UPDATE_TAG_NAME))

    @mock.patch("strategy_v2.resources.resource.strategy_v2.list_has_update_strategy")
    def test_list_strategy_tags_counts_global_draft(self, mock_list_updates):
        """全局草稿没有平台绑定，平台视角标签计数也应包含它"""
        mock_list_updates.return_value = []
        draft = Strategy.objects.create(
            namespace=self.namespace,
            strategy_name="draft-strategy",
            status=StrategyStatusChoices.DRAFT,
        )
        tag = Tag.objects.create(tag_name="DraftTag")
        StrategyTag.objects.create(strategy=draft, tag=tag)

        tags = self.resource.strategy_v2.list_strategy_tags()

        tag_entry = next(item for item in tags if str(item.get("tag_id")) == str(tag.tag_id))
        self.assertEqual(tag_entry["strategy_count"], 1)

    @mock.patch("strategy_v2.resources.resource.strategy_v2.list_has_update_strategy")
    def test_list_strategy_tags_orders_by_binding_id(self, mock_list_updates):
        """标签列表按最近一次绑定记录 id 排序，而不是 tag_id"""
        mock_list_updates.return_value = []
        binding = ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.STRATEGY,
            resource_id=str(self.strategy.strategy_id),
            binding_type=BindingType.SCENE_BINDING,
        )
        ResourceBindingScene.objects.create(binding=binding, scene_id=self.scene.scene_id)
        # tag_id 顺序：OldTag < NewTag；绑定顺序：NewTag 先，OldTag 后
        old_tag = Tag.objects.create(tag_name="OldTag")
        new_tag = Tag.objects.create(tag_name="NewTag")
        StrategyTag.objects.create(strategy=self.strategy, tag=new_tag)
        StrategyTag.objects.create(strategy=self.strategy, tag=old_tag)

        tags = self.resource.strategy_v2.list_strategy_tags(scene_id=self.scene.scene_id)

        names = [item["tag_name"] for item in tags if item["tag_id"] != HAS_UPDATE_TAG_ID]
        self.assertEqual(names, ["NewTag", "OldTag"])

    @override_settings(BKBASE_API_VERSION="v3")
    @mock.patch("strategy_v2.resources.enhance_rt_fields")
    @mock.patch("strategy_v2.resources.api.bk_base.get_sensitivity_info_via_dataset")
    @mock.patch("strategy_v2.resources.api.bk_base.get_role_users_list")
    @mock.patch("strategy_v2.resources.api.bk_base.get_result_table")
    def test_get_rt_meta_merges_concurrent_results(
        self,
        mock_get_result_table,
        mock_get_role_users_list,
        mock_get_sensitivity_info,
        mock_enhance_fields,
    ):
        mock_get_result_table.return_value = {
            "fields": [{"field_name": "raw", "field_alias": "RAW", "field_type": "string"}]
        }
        mock_get_role_users_list.side_effect = [["tom"], ["jerry"]]
        mock_get_sensitivity_info.return_value = {"level": "private"}
        mock_enhance_fields.return_value = [{"field_name": "formatted"}]

        result = self.resource.strategy_v2.get_rt_meta(table_id="1")

        self.assertEqual(
            result["fields"],
            [{"field_name": "raw", "field_alias": "RAW", "field_type": "string"}],
        )
        self.assertEqual(result["managers"], ["tom"])
        self.assertEqual(result["formatted_fields"], [{"field_name": "formatted"}])

    @mock.patch("services.web.strategy_v2.resources.enhance_rt_fields")
    @mock.patch.object(GetRTMeta, "get_sensitivity_info")
    @mock.patch.object(GetRTMeta, "get_data_manager")
    @mock.patch.object(GetRTMeta, "get_meta")
    def test_get_rt_meta_thread_pool_preserves_otel_context(
        self,
        mock_get_meta,
        mock_get_data_manager,
        mock_get_sensitivity_info,
        mock_enhance_fields,
    ):
        provider = TracerProvider()
        seen_span_ids = []

        def capture_current_span(result):
            seen_span_ids.append(trace.get_current_span().get_span_context().span_id)
            return result

        mock_get_meta.side_effect = lambda table_id: capture_current_span(
            {"fields": [{"field_name": table_id, "field_alias": "RT", "field_type": "string"}]}
        )
        mock_get_data_manager.side_effect = lambda table_id: capture_current_span(
            {"managers": [table_id], "viewers": []}
        )
        mock_get_sensitivity_info.side_effect = lambda table_id: capture_current_span(
            {"sensitivity_info": {"level": table_id}}
        )
        mock_enhance_fields.return_value = [{"field_name": "formatted"}]

        with mock.patch("core.observability.trace.get_tracer_provider", return_value=provider):
            with start_observation_span("strategy.get_rt_meta") as parent_span:
                parent_span_id = parent_span.get_span_context().span_id
                result = GetRTMeta().perform_request({"table_id": "rt"})

        self.assertEqual(result["formatted_fields"], [{"field_name": "formatted"}])
        self.assertEqual(len(seen_span_ids), 3)
        self.assertTrue(all(span_id == parent_span_id for span_id in seen_span_ids))

    @mock.patch("services.web.strategy_v2.resources.enhance_rt_fields")
    @mock.patch.object(GetRTMeta, "get_sensitivity_info")
    @mock.patch.object(GetRTMeta, "get_data_manager")
    @mock.patch.object(GetRTMeta, "get_meta")
    def test_get_rt_meta_uses_resource_cache(
        self,
        mock_get_meta,
        mock_get_data_manager,
        mock_get_sensitivity_info,
        mock_enhance_fields,
    ):
        cache.clear()
        try:
            caches["locmem"].clear()
        except Exception:
            pass
        mock_get_meta.return_value = {"fields": [{"field_name": "raw", "field_alias": "RAW", "field_type": "string"}]}
        mock_get_data_manager.return_value = {"managers": ["tom"], "viewers": ["jerry"]}
        mock_get_sensitivity_info.return_value = {"sensitivity_info": {"level": "private"}}
        mock_enhance_fields.return_value = [{"field_name": "formatted"}]

        resource = GetRTMeta()
        first_result = resource.request({"table_id": "cache_rt"})
        second_result = resource.request({"table_id": "cache_rt"})

        self.assertEqual(first_result, second_result)
        self.assertEqual(GetRTMeta.cache_type.timeout, 10 * 60)
        mock_get_meta.assert_called_once()
        mock_get_data_manager.assert_called_once()
        mock_get_sensitivity_info.assert_called_once()
        mock_enhance_fields.assert_called_once()

    @override_settings(BKBASE_API_VERSION="v3")
    @mock.patch("strategy_v2.resources.resource.strategy_v2.get_rt_fields.bulk_request")
    def test_bulk_get_rt_fields_aligns_results(self, mock_bulk_request):
        mock_bulk_request.return_value = [
            [
                {
                    "label": "field_1",
                    "value": "field_1",
                    "alias": "field_1",
                    "field_type": "string",
                    "spec_field_type": "keyword",
                    "property": {},
                }
            ],
            [
                {
                    "label": "field_2",
                    "value": "field_2",
                    "alias": "field_2",
                    "field_type": "string",
                    "spec_field_type": "keyword",
                    "property": {},
                }
            ],
        ]

        result = self.resource.strategy_v2.bulk_get_rt_fields(table_ids="1,2")

        self.assertEqual(
            result,
            [
                {
                    "table_id": "1",
                    "fields": [
                        {
                            "label": "field_1",
                            "value": "field_1",
                            "alias": "field_1",
                            "field_type": "string",
                            "spec_field_type": "keyword",
                            "property": {},
                        }
                    ],
                },
                {
                    "table_id": "2",
                    "fields": [
                        {
                            "label": "field_2",
                            "value": "field_2",
                            "alias": "field_2",
                            "field_type": "string",
                            "spec_field_type": "keyword",
                            "property": {},
                        }
                    ],
                },
            ],
        )

    @mock.patch("services.web.strategy_v2.resources.TableHandler")
    def test_list_tables_invokes_handler(self, mock_table_handler):
        handler_instance = mock_table_handler.return_value
        handler_instance.list_tables.return_value = [{"bk_biz_name": "biz", "bk_biz_id": "rt"}]

        result = ListTables().perform_request({"table_type": "BizRt", "namespace": self.namespace})

        mock_table_handler.assert_called_once_with(table_type="BizRt", namespace=self.namespace)
        self.assertEqual(result, [{"bk_biz_name": "biz", "bk_biz_id": "rt"}])

    @mock.patch("services.web.strategy_v2.resources.TableHandler")
    def test_list_tables_eventlog_missing_scene_id_succeeds(self, mock_table_handler):
        """测试EventLog类型不传scene_id时走平台视角，不抛异常"""
        handler_instance = mock_table_handler.return_value
        handler_instance.list_tables.return_value = []
        result = ListTables().request({"table_type": "EventLog", "namespace": self.namespace})
        self.assertEqual(result, [])

    @mock.patch("services.web.strategy_v2.resources.bkbase_query.query_sync")
    @mock.patch("services.web.strategy_v2.resources.bkbase_metadata.get_result_table")
    @mock.patch("services.web.strategy_v2.resources.is_asset")
    def test_get_rt_last_data_adds_date_filter(self, mock_is_asset, mock_get_result_table, mock_query_sync):
        mock_is_asset.return_value = False
        mock_get_result_table.return_value = {"result_table_id": "1"}
        mock_query_sync.return_value = {"list": [{"k": "v"}]}

        result = GetRTLastData().get_last_data("1", 5)

        today = datetime.datetime.now().strftime('%Y%m%d')
        expected_sql = f"SELECT * FROM 1 WHERE thedate = {today} ORDER BY dteventtimestamp DESC LIMIT 5"
        mock_query_sync.assert_called_once_with(sql=expected_sql)
        self.assertEqual(result["last_data"], [{"k": "v"}])
