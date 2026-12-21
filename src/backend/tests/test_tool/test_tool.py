import hashlib
import uuid
from copy import deepcopy
from datetime import timedelta
from importlib import import_module
from typing import Type
from unittest import mock
from unittest.mock import MagicMock, patch

from bk_resource import Resource
from django.test import TestCase
from django.utils import timezone
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory

from api.bk_base.default import UserAuthBatchCheck
from apps.meta.models import Tag
from apps.permission.handlers.permission import Permission
from core.sql.parser.praser import SqlQueryAnalysis
from core.testing import assert_list_contains
from services.web.scene.constants import (
    BindingType,
    PanelStatus,
    ResourceVisibilityType,
    SceneStatus,
    VisibilityScope,
)
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.tool.constants import (
    ApiOutputFieldType,
    ApiToolConfig,
    ApiVariablePosition,
    DataSearchConfigTypeEnum,
    FieldCategory,
    SQLDataSearchConfig,
    SQLDataSearchInputVariable,
    SQLDataSearchOutputField,
    Table,
    ToolTypeEnum,
)
from services.web.tool.exceptions import ToolTypeNotSupport
from services.web.tool.models import (
    BkVisionToolConfig,
    DataSearchToolConfig,
    Tool,
    ToolFavorite,
    ToolTag,
)
from services.web.tool.resources import (
    CreatePlatformSceneTool,
    CreateSceneScopeTool,
    CreateTool,
    DeleteTool,
    GetToolDetail,
    GetToolEnumMappingByCollection,
    GetToolEnumMappingByCollectionKeys,
    ListTool,
    RecordToolRecentUsage,
    ToolExecuteDebug,
    UpdatePlatformSceneTool,
    UpdateTool,
    UserQueryTableAuthCheck,
)
from services.web.tool.serializers import (
    ListRequestSerializer,
    PlatformSceneToolCreateRequestSerializer,
    PlatformSceneToolUpdateRequestSerializer,
    SceneScopeToolCreateRequestSerializer,
    SceneScopeToolUpdateRequestSerializer,
    ToolListResponseSerializer,
)
from services.web.tool.views import ToolViewSet
from services.web.vision.models import Scenario, VisionPanel


class ToolResourceTestCase(TestCase):
    def setUp(self):
        self.uid = str(uuid.uuid4())
        self.uid_2 = str(uuid.uuid4())
        self.namespace = "default_ns"
        self.scene = Scene.objects.create(name="tool-scene")
        self.scene_id = self.scene.scene_id

        self.sql_tool = Tool.objects.create(
            uid=self.uid,
            version=1,
            name="SQL Tool",
            namespace=self.namespace,
            tool_type=ToolTypeEnum.DATA_SEARCH.value,
            config=SQLDataSearchConfig(
                sql="select f1 from test_table",
                referenced_tables=[Table(table_name="test_table")],
                input_variable=[
                    SQLDataSearchInputVariable(
                        raw_name="date_range",
                        required=True,
                        display_name="日期范围",
                        field_category=FieldCategory.TIME_RANGE_SELECT,
                        default_value=None,
                    ),
                ],
                output_fields=[SQLDataSearchOutputField(raw_name="thedate", display_name="日期")],
            ).model_dump(),
            is_deleted=False,
            description="SQL Tool Desc",
            updated_at=timezone.now(),
        )
        DataSearchToolConfig.objects.create(
            tool=self.sql_tool,
            data_search_config_type=DataSearchConfigTypeEnum.SQL,
            sql="select 1",
        )

        self.bkvision_uid = str(uuid.uuid4())
        self.bk_tool = self._create_bkvision_tool(self.uid_2, self.bkvision_uid, self.namespace)

        self.tag1 = Tag.objects.create(tag_name="tag1")
        self.tag2 = Tag.objects.create(tag_name="tag2")
        ToolTag.objects.create(tool_uid=self.sql_tool.uid, tag_id=self.tag1.tag_id)
        ToolTag.objects.create(tool_uid=self.bk_tool.uid, tag_id=self.tag2.tag_id)
        self._bind_tools()
        self.api_debug_config = {
            "api_config": {
                "url": "http://example.com/{path_id}",
                "method": "GET",
                "auth_config": {"method": "none"},
                "headers": [],
            },
            "input_variable": [
                {
                    "raw_name": "path_id",
                    "display_name": "Path ID",
                    "required": True,
                    "var_name": "path_id",
                    "field_category": FieldCategory.INPUT.value,
                    "is_show": True,
                    "position": ApiVariablePosition.PATH.value,
                }
            ],
            "output_config": {"enable_grouping": False, "groups": []},
        }
        # Mock 权限校验
        self.patcher_auth = mock.patch.object(
            UserAuthBatchCheck,
            "perform_request",
            return_value=[
                {"object_id": "test_table", "result": True, "user_id": "test_user", "permission": {"read": True}}
            ],
        )
        self.mock_auth_check = self.patcher_auth.start()

    def tearDown(self):
        mock.patch.stopall()

    def _create_bkvision_tool(self, tool_uid, vision_uid, namespace):
        example_var = {
            "raw_name": "test_field",
            "display_name": "测试字段",
            "description": "字段描述",
            "field_category": "button",
            "required": True,
            "default_value": "default_val",
        }
        example_var2 = {
            "raw_name": "list_field",
            "display_name": "列表字段",
            "description": "列表默认值",
            "field_category": "selector",
            "required": False,
            "default_value": [1, 2, 3],
        }
        tool = Tool.objects.create(
            uid=tool_uid,
            version=1,
            name="BK Vision Tool",
            namespace=namespace,
            tool_type=ToolTypeEnum.BK_VISION.value,
            config={"uid": vision_uid, "input_variable": [example_var, example_var2]},
            is_deleted=False,
            description="BK Vision Tool Desc",
            updated_at=timezone.now(),
        )
        panel = VisionPanel.objects.create(
            id=uuid.uuid4(),
            vision_id=vision_uid,
            name=tool.name,
            scenario=Scenario.TOOL.value,
            handler="VisionHandler",
        )
        BkVisionToolConfig.objects.create(tool=tool, panel=panel)
        return tool

    def _bind_tools(self):
        ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.TOOL,
            resource_id=self.sql_tool.uid,
            binding_type=BindingType.PLATFORM_BINDING,
            visibility_type=VisibilityScope.ALL_VISIBLE,
        )
        scene_binding = ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.TOOL,
            resource_id=self.bk_tool.uid,
            binding_type=BindingType.SCENE_BINDING,
        )
        ResourceBindingScene.objects.create(binding=scene_binding, scene_id=self.scene_id)

    def _call_resource_with_request(self, resource_cls: Type[Resource], data):
        factory = APIRequestFactory()
        django_request = factory.post('/fake-url/', data, format='json')
        drf_request = Request(django_request)

        resource = resource_cls()
        request_data = dict(data)
        if resource_cls is ListTool:
            request_data.setdefault("scope_type", "scene")
            request_data.setdefault("scope_id", str(self.scene_id))
            with (
                patch("services.web.tool.resources.ScopePermission.get_scene_ids", return_value=[self.scene_id]),
                patch("services.web.tool.resources.ScopePermission.get_system_ids", return_value=[]),
            ):
                response = resource.request(request_data, _request=drf_request)
        else:
            response = resource.request(request_data, _request=drf_request)
        if hasattr(response, "data"):
            if isinstance(response.data, list):
                return response.data
            return response.data.get("results", [])
        return response

    def test_list_tool_route_disables_paginate(self):
        """测试工具列表路由不启用框架分页"""

        list_route = next(
            route
            for route in ToolViewSet.resource_routes
            if route.method == "GET" and route.endpoint == "" and route.resource_class.__name__ == ListTool.__name__
        )
        self.assertFalse(list_route.enable_paginate)

    def test_list_tool_declares_response_serializer(self):
        """测试工具列表声明响应序列化器，确保 Swagger 生成结构化响应"""

        self.assertIs(ListTool.ResponseSerializer, ToolListResponseSerializer)
        self.assertTrue(ListTool.many_response_data)

    def test_list_tool(self):
        data = {"keyword": "SQL", "page": 1, "page_size": 10}
        result = self._call_resource_with_request(ListTool, data)
        tool_names = [item["name"] for item in result]
        self.assertIn("SQL Tool", tool_names)
        self.assertNotIn("config", result[0])

        data_empty = {"keyword": "", "page": 1, "page_size": 10}
        all_result = self._call_resource_with_request(ListTool, data_empty)
        self.assertGreaterEqual(len(all_result), 2)
        binding_type_map = {item["name"]: item["binding_type"] for item in all_result}
        self.assertEqual(binding_type_map["SQL Tool"], BindingType.PLATFORM_BINDING)
        self.assertEqual(binding_type_map["BK Vision Tool"], BindingType.SCENE_BINDING)

        extra_uid = str(uuid.uuid4())
        Tool.objects.create(
            uid=extra_uid,
            version=1,
            name="Extra Tool",
            namespace=self.namespace,
            tool_type=ToolTypeEnum.DATA_SEARCH.value,
            config=self.sql_tool.config,
            is_deleted=False,
            description="Extra Tool Desc",
            updated_at=timezone.now(),
        )
        ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.TOOL,
            resource_id=extra_uid,
            binding_type=BindingType.PLATFORM_BINDING,
            visibility_type=VisibilityScope.ALL_VISIBLE,
        )
        data_paged = {"keyword": "", "page": 1, "page_size": 2}
        paged_result = self._call_resource_with_request(ListTool, data_paged)
        self.assertEqual(len(paged_result), 3)

        self.sql_tool.status = PanelStatus.PUBLISHED
        self.sql_tool.save(update_fields=["status"])
        status_result = self._call_resource_with_request(
            ListTool,
            {"keyword": "", "status": PanelStatus.PUBLISHED, "page": 1, "page_size": 10},
        )
        self.assertTrue(all(item["status"] == PanelStatus.PUBLISHED for item in status_result))

        tag_result_2 = self._call_resource_with_request(
            ListTool, {"keyword": "", "page": 1, "page_size": 10, "tags": [self.tag1.tag_id, self.tag2.tag_id]}
        )
        tag_names_2 = [item["name"] for item in tag_result_2]
        self.assertIn("SQL Tool", tag_names_2)
        self.assertIn("BK Vision Tool", tag_names_2)

    def test_tool_status_default_compatibility(self):
        migration_module = import_module("services.web.tool.migrations.0011_add_scope_fields_to_tool")
        status_field_op = next(
            operation
            for operation in migration_module.Migration.operations
            if getattr(operation, "name", None) == "status"
        )
        self.assertEqual(status_field_op.field.default, PanelStatus.PUBLISHED)

        tool = Tool.objects.create(
            uid=str(uuid.uuid4()),
            version=1,
            name="status-default-tool",
            namespace=self.namespace,
            tool_type=ToolTypeEnum.DATA_SEARCH.value,
            config={},
            is_deleted=False,
            description="status default test",
            updated_at=timezone.now(),
        )
        self.assertEqual(tool.status, PanelStatus.UNPUBLISHED)

    def test_tool_unique_together_is_uid_version(self):
        unique_together = {tuple(item) for item in Tool._meta.unique_together}

        self.assertIn(("uid", "version"), unique_together)
        self.assertNotIn(("uid", "version", "name"), unique_together)

    def test_create_tool_rejects_duplicate_latest_name(self):
        data = {
            "name": "duplicate-latest-name",
            "namespace": "default_ns",
            "tool_type": ToolTypeEnum.DATA_SEARCH.value,
            "data_search_config_type": DataSearchConfigTypeEnum.SQL.value,
            "config": {
                "sql": "select * from test",
                "referenced_tables": [],
                "input_variable": [],
                "output_fields": [],
            },
            "description": "desc",
            "tags": [],
        }
        first = CreateTool().request(data)

        with self.assertRaises(Exception):
            CreateTool().request(deepcopy(data))

        self.assertEqual(Tool.last_version_tool(first["uid"]).name, "duplicate-latest-name")

    def test_create_tool_allows_name_that_only_exists_on_history_version(self):
        historical_uid = str(uuid.uuid4())
        Tool.objects.create(
            uid=historical_uid,
            version=1,
            name="historical-tool-name",
            namespace=self.namespace,
            tool_type=ToolTypeEnum.DATA_SEARCH.value,
            config={},
            is_deleted=False,
            description="historical version",
            updated_at=timezone.now(),
        )
        Tool.objects.create(
            uid=historical_uid,
            version=2,
            name="latest-tool-name",
            namespace=self.namespace,
            tool_type=ToolTypeEnum.DATA_SEARCH.value,
            config={},
            is_deleted=False,
            description="latest version",
            updated_at=timezone.now(),
        )

        created = CreateTool().request(
            {
                "name": "historical-tool-name",
                "namespace": "default_ns",
                "tool_type": ToolTypeEnum.DATA_SEARCH.value,
                "data_search_config_type": DataSearchConfigTypeEnum.SQL.value,
                "config": {
                    "sql": "select * from test",
                    "referenced_tables": [],
                    "input_variable": [],
                    "output_fields": [],
                },
                "description": "desc",
                "tags": [],
            }
        )

        self.assertEqual(Tool.last_version_tool(created["uid"]).name, "historical-tool-name")

    def test_update_tool_allows_same_name_for_same_uid(self):
        updated = UpdateTool().request(
            {
                "uid": self.sql_tool.uid,
                "name": self.sql_tool.name,
                "description": "same name is allowed on same uid",
                "tags": [],
            }
        )

        self.assertEqual(updated["uid"], self.sql_tool.uid)

    def test_update_tool_rejects_duplicate_latest_name_from_other_uid(self):
        with self.assertRaises(Exception):
            UpdateTool().request(
                {
                    "uid": self.sql_tool.uid,
                    "name": self.bk_tool.name,
                    "description": "duplicate name is not allowed",
                    "tags": [],
                }
            )

    def test_create_tool_sql(self):
        resource = CreateTool()
        data = {
            "name": "New SQL Tool",
            "namespace": "default_ns",
            "tool_type": ToolTypeEnum.DATA_SEARCH.value,
            "data_search_config_type": DataSearchConfigTypeEnum.SQL.value,
            "config": {
                "sql": "select * from test",
                "referenced_tables": [],
                "input_variable": [],
                "output_fields": [],
            },
            "description": "desc",
        }
        tool = resource(data)

        ToolTag.objects.create(tool_uid=tool["uid"], tag_id=self.tag1.tag_id)
        self.assertTrue(ToolTag.objects.filter(tool_uid=tool["uid"], tag_id=self.tag1.tag_id).exists())

        config = DataSearchToolConfig.objects.filter(tool__uid=tool["uid"]).first()
        self.assertIsNotNone(config)
        self.assertEqual(config.sql, "select * from test")

    def test_create_tool_bkvision(self):
        resource = CreateTool()
        new_uid = str(uuid.uuid4())
        vision_uid = str(uuid.uuid4())
        example_var = {
            "raw_name": "test_field",
            "display_name": "测试字段",
            "description": "字段描述",
            "field_category": "button",
            "required": True,
            "default_value": "default_val",
            "raw_default_value": "default_val",
            "is_default_value": True,
        }
        example_var2 = {
            "raw_name": "list_field",
            "display_name": "列表字段",
            "description": "列表默认值",
            "field_category": "selector",
            "required": False,
            "default_value": [1, 2, 3],
            "raw_default_value": [1, 2, 3],
            "is_default_value": True,
        }
        data = {
            "uid": new_uid,
            "version": 1,
            "name": "New BK Vision Tool",
            "namespace": "default_ns",
            "tool_type": ToolTypeEnum.BK_VISION.value,
            "config": {"uid": vision_uid, "input_variable": [example_var, example_var2]},
            "description": "desc",
        }
        tool = resource(data)
        panel = VisionPanel.objects.filter(vision_id=vision_uid, is_deleted=False).first()
        self.assertIsNotNone(panel)

        bk_config = BkVisionToolConfig.objects.filter(tool__uid=tool['uid']).first()
        self.assertIsNotNone(bk_config)
        self.assertEqual(bk_config.panel.id, panel.id)
        # bkvision config should include the example input_variable
        tool_obj: Tool = Tool.objects.get(uid=tool['uid'], version=tool['version'])
        self.assertEqual(tool_obj.config.get("input_variable"), [example_var, example_var2])

    def test_update_tool_no_config_change(self):
        data = {
            "uid": self.sql_tool.uid,
            "version": 1,
            "name": "Updated SQL Tool",
            "namespace": self.sql_tool.namespace,
            "config": self.sql_tool.config,
            "description": "updated desc",
            "tags": [],
        }
        updated_tool = UpdateTool()(data)
        # 修改：全部改为字典键访问
        self.assertEqual(updated_tool['version'], 1)
        self.assertEqual(updated_tool['uid'], self.sql_tool.uid)

    def test_update_tool_with_config_change(self):
        resource = UpdateTool()
        new_config = {
            "sql": "select a from dual",
            "referenced_tables": [],
            "input_variable": [],
            "output_fields": [],
        }
        data = {
            "uid": self.sql_tool.uid,
            "name": "Updated SQL Tool v2",
            "namespace": self.sql_tool.namespace,
            "config": new_config,
            "description": "updated desc",
            "update_fields": ["name", "description"],
            "tags": [self.tag2.tag_name],
        }
        new_tool = resource(data)
        # 修改：全部改为字典键访问
        self.assertEqual(new_tool['version'], self.sql_tool.version + 1)
        self.assertEqual(new_tool['uid'], self.sql_tool.uid)

    def test_create_tool_default_status_published(self):
        """创建不传 status 时默认在工具广场展示（与需求创建页默认开启对齐）"""
        data = {
            "name": "default-status-tool",
            "namespace": "default_ns",
            "tool_type": ToolTypeEnum.DATA_SEARCH.value,
            "data_search_config_type": DataSearchConfigTypeEnum.SQL.value,
            "config": {
                "sql": "select * from test",
                "referenced_tables": [],
                "input_variable": [],
                "output_fields": [],
            },
            "description": "desc",
            "tags": [],
        }

        resp = CreateTool().request(data)

        self.assertEqual(Tool.last_version_tool(resp["uid"]).status, PanelStatus.PUBLISHED)

    def test_update_tool_without_tags_keeps_existing(self):
        """编辑不传 tags 时保持现有标签（原版本路径）"""
        UpdateTool().request(
            {
                "uid": self.sql_tool.uid,
                "name": self.sql_tool.name,
                "description": "update without tags",
            }
        )

        self.assertTrue(ToolTag.objects.filter(tool_uid=self.sql_tool.uid, tag_id=self.tag1.tag_id).exists())

    def test_update_tool_new_version_without_tags_keeps_existing(self):
        """编辑不传 tags 且 config 变更（新版本路径）时保持现有标签"""
        UpdateTool().request(
            {
                "uid": self.sql_tool.uid,
                "name": self.sql_tool.name,
                "namespace": self.sql_tool.namespace,
                "config": {
                    "sql": "select b from dual",
                    "referenced_tables": [],
                    "input_variable": [],
                    "output_fields": [],
                },
                "description": "new version without tags",
            }
        )

        self.assertTrue(ToolTag.objects.filter(tool_uid=self.sql_tool.uid, tag_id=self.tag1.tag_id).exists())

    def test_update_tool_preserve_creator_on_new_version(self):
        """创建新版本时应保持创建人与旧版本一致"""
        # 将旧版本创建人设为特定用户
        self.sql_tool.created_by = "origin_user"
        # 将旧版本创建时间设为固定时间
        fixed_created_at = timezone.now() - timedelta(days=7)
        self.sql_tool.created_at = fixed_created_at
        # 不更新操作记录，以免被自动覆盖
        self.sql_tool.save(update_record=False, update_fields=["created_by", "created_at"])

        new_config = {
            "sql": "select now()",
            "referenced_tables": [],
            "input_variable": [],
            "output_fields": [],
        }
        data = {
            "uid": self.sql_tool.uid,
            "name": "Updated SQL Tool v2",
            "namespace": self.sql_tool.namespace,
            "config": new_config,
            "description": "updated desc",
            "tags": [],
        }

        # 模拟当前操作者与创建人不同
        with patch("services.web.tool.resources.get_request_username", return_value="another_user"):
            UpdateTool().perform_request(data)

        # 校验：新版本创建人应与旧版本一致
        created_new = Tool.objects.get(uid=self.sql_tool.uid, version=self.sql_tool.version + 1)
        self.assertEqual(created_new.created_by, "origin_user")
        # 校验：新版本创建时间应与旧版本一致
        self.assertEqual(created_new.created_at, fixed_created_at)

    def test_delete_tool(self):
        resource = DeleteTool()
        uid = self.sql_tool.uid

        self.assertTrue(ToolTag.objects.filter(tool_uid=uid).exists())  # 删除前存在 tag

        resource({"uid": uid})
        tool_exists = Tool.objects.filter(uid=uid, is_deleted=False).exists()
        self.assertFalse(tool_exists)

        # 补充：tag 自动删除
        self.assertFalse(ToolTag.objects.filter(tool_uid=uid).exists())

    def test_delete_tool_referenced_by_strategy(self):
        """被策略引用的工具禁止删除（与广场展示解耦）；解除引用后可删除"""
        from services.web.strategy_v2.constants import StrategyFieldSourceEnum
        from services.web.strategy_v2.models import Strategy, StrategyTool
        from services.web.tool.exceptions import ToolUsedByStrategyCannotDelete

        strategy = Strategy.objects.create(namespace=self.namespace, strategy_name="ref-strategy")
        StrategyTool.objects.create(
            strategy=strategy,
            tool_uid=self.sql_tool.uid,
            tool_version=self.sql_tool.version,
            field_name="operator",
            field_source=StrategyFieldSourceEnum.BASIC.value,
        )

        with self.assertRaises(ToolUsedByStrategyCannotDelete):
            DeleteTool()({"uid": self.sql_tool.uid})
        self.assertIsNotNone(Tool.last_version_tool(self.sql_tool.uid))

        # 解除引用后可删除
        StrategyTool.objects.filter(strategy=strategy).delete()
        DeleteTool()({"uid": self.sql_tool.uid})
        self.assertIsNone(Tool.last_version_tool(self.sql_tool.uid))

    def test_record_recent_usage(self):
        """点击打开工具即记录最近使用（无需执行）；仅可见工具被记录"""
        with (
            patch("services.web.tool.resources.get_request_username", return_value=self.uid),
            patch(
                "services.web.tool.resources.ScopePermission.check_resource_permission", return_value=True
            ) as mock_visible,
            patch("services.web.tool.resources.recent_tool_usage_manager.record_usage") as mock_record,
        ):
            resp = RecordToolRecentUsage().request({"uid": self.sql_tool.uid})

        self.assertTrue(resp["recorded"])
        mock_record.assert_called_once_with(self.uid, self.sql_tool.uid)
        mock_visible.assert_called_once()

    def test_record_recent_usage_invisible_tool_not_recorded(self):
        """不可见工具不记录最近使用（防止对不可见工具刷记录）"""
        with (
            patch("services.web.tool.resources.get_request_username", return_value=self.uid),
            patch("services.web.tool.resources.ScopePermission.check_resource_permission", return_value=False),
            patch("services.web.tool.resources.recent_tool_usage_manager.record_usage") as mock_record,
        ):
            resp = RecordToolRecentUsage().request({"uid": self.sql_tool.uid})

        self.assertFalse(resp["recorded"])
        mock_record.assert_not_called()

    def test_record_recent_usage_tool_not_exist(self):
        from services.web.tool.exceptions import ToolDoesNotExist

        with self.assertRaises(ToolDoesNotExist):
            RecordToolRecentUsage().request({"uid": "not-exist-uid"})

    def test_list_tool_filter_only_created_by_me(self):
        with patch("services.web.tool.resources.get_request_username", return_value=self.uid):
            data = {
                "keyword": "",
                "tags": [],
                "my_created": True,
                "recent_used": False,
                "page": 1,
                "page_size": 10,
            }
            result = self._call_resource_with_request(ListTool, data)
            self.assertTrue(all(tool["created_by"] == self.uid for tool in result))

    def test_list_tool_filter_recent_uids_flag(self):
        recent_uids = [self.sql_tool.uid, self.bk_tool.uid]

        with (
            patch(
                "services.web.tool.resources.recent_tool_usage_manager.get_all_recent_uids",
                return_value=recent_uids,
            ),
            patch("services.web.tool.resources.get_request_username", return_value=self.uid),
        ):
            data = {
                "keyword": "",
                "tags": [],
                "my_created": False,
                "recent_used": True,
                "page": 1,
                "page_size": 10,
            }
            result = self._call_resource_with_request(ListTool, data)
            result_uids = [tool["uid"] for tool in result]
            self.assertEqual(result_uids, recent_uids)

    def test_list_tool_filter_recent_uids_ignores_sort(self):
        recent_uids = [self.sql_tool.uid, self.bk_tool.uid]

        with (
            patch(
                "services.web.tool.resources.recent_tool_usage_manager.get_all_recent_uids",
                return_value=recent_uids,
            ),
            patch("services.web.tool.resources.get_request_username", return_value=self.uid),
        ):
            data = {
                "keyword": "",
                "recent_used": True,
                "sort": ["name"],
                "page": 1,
                "page_size": 10,
            }
            result = self._call_resource_with_request(ListTool, data)

        self.assertEqual([tool["uid"] for tool in result], recent_uids)

    def test_list_tool_sort_by_name_ignores_default_favorite_first(self):
        ToolFavorite.objects.create(tool_uid=self.sql_tool.uid, username=self.uid)

        with patch("services.web.tool.resources.get_request_username", return_value=self.uid):
            result = self._call_resource_with_request(
                ListTool,
                {"keyword": "", "sort": ["name"], "page": 1, "page_size": 10},
            )

        self.assertEqual([tool["uid"] for tool in result[:2]], [self.bk_tool.uid, self.sql_tool.uid])

    def test_list_tool_sort_by_updated_at_desc(self):
        old_time = timezone.now() - timedelta(days=2)
        new_time = timezone.now()
        self.sql_tool.updated_at = new_time
        self.sql_tool.save(update_record=False, update_fields=["updated_at"])
        self.bk_tool.updated_at = old_time
        self.bk_tool.save(update_record=False, update_fields=["updated_at"])

        result = self._call_resource_with_request(
            ListTool,
            {"keyword": "", "sort": ["-updated_at"], "page": 1, "page_size": 10},
        )

        self.assertEqual(result[0]["uid"], self.sql_tool.uid)

    def _list_tools_default_order(self, recent_scores=None):
        """以默认排序调用 ListTool，并 mock 掉按人隔离的 Redis 数据（最近使用时间戳）"""
        with (
            patch("services.web.tool.resources.get_request_username", return_value=self.uid),
            patch(
                "services.web.tool.resources.recent_tool_usage_manager.get_recent_scores",
                return_value=recent_scores or {},
            ),
        ):
            return self._call_resource_with_request(
                ListTool,
                {"keyword": "", "tags": [], "page": 1, "page_size": 10},
            )

    def test_list_tool_default_order_favorite_first(self):
        ToolFavorite.objects.create(tool_uid=self.bk_tool.uid, username=self.uid)

        result = self._list_tools_default_order()

        self.assertEqual(result[0]["uid"], self.bk_tool.uid)

    def test_list_tool_default_order_recent_second(self):
        ToolFavorite.objects.create(tool_uid=self.sql_tool.uid, username=self.uid)

        result = self._list_tools_default_order(recent_scores={self.bk_tool.uid: 100})

        # 收藏优先，其次最近使用
        self.assertEqual([tool["uid"] for tool in result[:2]], [self.sql_tool.uid, self.bk_tool.uid])

    def test_list_tool_default_order_recent_by_time_desc(self):
        """最近使用按点击时间倒序：最近使用的排在前"""
        # bk_tool 时间更新 → 排前
        result = self._list_tools_default_order(recent_scores={self.sql_tool.uid: 100, self.bk_tool.uid: 200})
        self.assertEqual([tool["uid"] for tool in result[:2]], [self.bk_tool.uid, self.sql_tool.uid])

        # 反转时间：sql_tool 更新 → 排前
        result = self._list_tools_default_order(recent_scores={self.sql_tool.uid: 300, self.bk_tool.uid: 200})
        self.assertEqual([tool["uid"] for tool in result[:2]], [self.sql_tool.uid, self.bk_tool.uid])

    def test_list_tool_favorites_tag_keeps_name_order(self):
        """我的收藏标签保持 收藏>名称 排序，不受最近使用时间影响（回归）"""
        from services.web.tool.constants import ToolTagsEnum

        ToolFavorite.objects.create(tool_uid=self.sql_tool.uid, username=self.uid)
        ToolFavorite.objects.create(tool_uid=self.bk_tool.uid, username=self.uid)

        with (
            patch("services.web.tool.resources.get_request_username", return_value=self.uid),
            patch(
                "services.web.tool.resources.recent_tool_usage_manager.get_recent_scores",
                return_value={self.bk_tool.uid: 200, self.sql_tool.uid: 100},
            ) as mock_scores,
        ):
            result = self._call_resource_with_request(
                ListTool,
                {"keyword": "", "tags": [int(ToolTagsEnum.FAVORITE_TOOLS.value)], "page": 1, "page_size": 10},
            )

        # 两个收藏项按名称排序（即使 bk_tool 最近使用时间更新也不提前）
        expected = sorted([self.sql_tool, self.bk_tool], key=lambda t: t.name)
        self.assertEqual([tool["uid"] for tool in result[:2]], [t.uid for t in expected])
        mock_scores.assert_not_called()  # 我的收藏分支不读最近使用

    def test_list_tool_default_order_redis_down_degrades(self):
        # Redis 故障时排序降级为 收藏 > 名称，接口不报错
        with (
            patch("services.web.tool.resources.get_request_username", return_value=self.uid),
            patch(
                "services.web.tool.resources.recent_tool_usage_manager.get_recent_scores",
                side_effect=Exception("redis down"),
            ),
        ):
            result = self._call_resource_with_request(
                ListTool,
                {"keyword": "", "tags": [], "page": 1, "page_size": 10},
            )

        self.assertEqual(len(result), 2)

    def test_list_tool_request_serializer_reject_scene_binding_in_system_scope(self):
        serializer = ListRequestSerializer(
            data={
                "scope_type": "system",
                "scope_id": "bkbase",
                "binding_type": BindingType.SCENE_BINDING,
            }
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("binding_type", serializer.errors)

    def test_list_tool_request_serializer_reject_recent_used_sort(self):
        serializer = ListRequestSerializer(data={"sort": ["recent_used"]})
        self.assertFalse(serializer.is_valid())
        self.assertIn("sort", serializer.errors)

    def test_list_tool_request_serializer_scope_is_optional(self):
        serializer = ListRequestSerializer(data={"keyword": ""})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_list_tool_request_serializer_no_scope_support_scene_binding(self):
        serializer = ListRequestSerializer(data={"binding_type": BindingType.SCENE_BINDING})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_list_tool_no_scope_scene_binding_excludes_soft_deleted_scene(self):
        self.scene.delete()

        factory = APIRequestFactory()
        django_request = factory.post('/fake-url/', {}, format='json')
        drf_request = Request(django_request)

        response = ListTool().request(
            {
                "binding_type": BindingType.SCENE_BINDING,
                "page": 1,
                "page_size": 10,
            },
            _request=drf_request,
        )

        data = response.data if hasattr(response, "data") else response
        self.assertEqual(data, [])

    def test_list_tool_filter_by_status_list(self):
        """测试按状态列表过滤工具"""
        self.sql_tool.status = PanelStatus.PUBLISHED
        self.sql_tool.save(update_fields=["status"])
        self.bk_tool.status = PanelStatus.UNPUBLISHED
        self.bk_tool.save(update_fields=["status"])

        result = self._call_resource_with_request(
            ListTool,
            {"keyword": "", "status": [PanelStatus.PUBLISHED, PanelStatus.UNPUBLISHED], "page": 1, "page_size": 10},
        )
        self.assertGreaterEqual(len(result), 2)

        result_single = self._call_resource_with_request(
            ListTool,
            {"keyword": "", "status": [PanelStatus.PUBLISHED], "page": 1, "page_size": 10},
        )
        self.assertTrue(all(item["status"] == PanelStatus.PUBLISHED for item in result_single))

    def test_list_tool_filter_by_name_list(self):
        """测试按名称列表过滤工具（icontains 模糊匹配，多值 OR 关系）"""
        result = self._call_resource_with_request(
            ListTool,
            {"keyword": "", "name": ["SQL"], "page": 1, "page_size": 10},
        )
        self.assertTrue(all("SQL" in item["name"] or "sql" in item["name"].lower() for item in result))
        self.assertGreaterEqual(len(result), 1)

        result_multi = self._call_resource_with_request(
            ListTool,
            {"keyword": "", "name": ["SQL", "Vision"], "page": 1, "page_size": 10},
        )
        self.assertGreaterEqual(len(result_multi), 2)

    def test_list_tool_filter_by_description_list(self):
        """测试按描述列表过滤工具（icontains 模糊匹配，多值 OR 关系）"""
        result = self._call_resource_with_request(
            ListTool,
            {"keyword": "", "description": ["SQL Tool Desc"], "page": 1, "page_size": 10},
        )
        self.assertGreaterEqual(len(result), 1)
        self.assertTrue(any("SQL Tool" in item["name"] for item in result))

        result_multi = self._call_resource_with_request(
            ListTool,
            {"keyword": "", "description": ["SQL Tool Desc", "BK Vision"], "page": 1, "page_size": 10},
        )
        self.assertGreaterEqual(len(result_multi), 2)

    def test_list_tool_filter_by_tool_type_list(self):
        """测试按工具类型列表过滤工具（精确匹配，多值 IN 关系）"""
        result = self._call_resource_with_request(
            ListTool,
            {"keyword": "", "tool_type": [ToolTypeEnum.DATA_SEARCH.value], "page": 1, "page_size": 10},
        )
        self.assertTrue(all(item["tool_type"] == ToolTypeEnum.DATA_SEARCH.value for item in result))
        self.assertGreaterEqual(len(result), 1)

        result_multi = self._call_resource_with_request(
            ListTool,
            {
                "keyword": "",
                "tool_type": [ToolTypeEnum.DATA_SEARCH.value, ToolTypeEnum.BK_VISION.value],
                "page": 1,
                "page_size": 10,
            },
        )
        self.assertGreaterEqual(len(result_multi), 2)

    def test_list_tool_filter_by_updated_by_list(self):
        """测试按更新人列表过滤工具（精确匹配，多值 IN 关系）"""
        Tool.objects.filter(uid=self.sql_tool.uid, version=self.sql_tool.version).update(
            _update_record=False, updated_by="alice"
        )
        Tool.objects.filter(uid=self.bk_tool.uid, version=self.bk_tool.version).update(
            _update_record=False, updated_by="bob"
        )

        result = self._call_resource_with_request(
            ListTool,
            {"keyword": "", "updated_by": ["alice"], "page": 1, "page_size": 10},
        )
        self.assertTrue(all(item["updated_by"] == "alice" for item in result))
        self.assertGreaterEqual(len(result), 1)

        result_multi = self._call_resource_with_request(
            ListTool,
            {"keyword": "", "updated_by": ["alice", "bob"], "page": 1, "page_size": 10},
        )
        self.assertGreaterEqual(len(result_multi), 2)

    def test_list_tool_multi_filters_and_relation(self):
        """测试多个过滤条件之间为 AND 关系"""
        Tool.objects.filter(uid=self.sql_tool.uid, version=self.sql_tool.version).update(
            _update_record=False, updated_by="alice"
        )

        result = self._call_resource_with_request(
            ListTool,
            {
                "keyword": "",
                "name": ["SQL"],
                "tool_type": [ToolTypeEnum.DATA_SEARCH.value],
                "updated_by": ["alice"],
                "page": 1,
                "page_size": 10,
            },
        )
        self.assertGreaterEqual(len(result), 1)
        self.assertTrue(all("SQL" in item["name"] or "sql" in item["name"].lower() for item in result))
        self.assertTrue(all(item["tool_type"] == ToolTypeEnum.DATA_SEARCH.value for item in result))

    def test_platform_tool_create_serializer_ignores_scene_id(self):
        serializer = PlatformSceneToolCreateRequestSerializer(
            data={
                "tool_type": ToolTypeEnum.API.value,
                "config": self.api_debug_config,
                "name": "platform-api-tool",
                "tags": [],
                "scene_id": self.scene_id,
            }
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertNotIn("scene_id", serializer.validated_data)

    def test_platform_tool_update_serializer_ignores_scene_id(self):
        serializer = PlatformSceneToolUpdateRequestSerializer(
            data={
                "uid": self.sql_tool.uid,
                "tags": [],
                "scene_id": self.scene_id,
            }
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertNotIn("scene_id", serializer.validated_data)

    def test_scene_tool_create_serializer_requires_scene_id(self):
        serializer = SceneScopeToolCreateRequestSerializer(
            data={
                "tool_type": ToolTypeEnum.API.value,
                "config": self.api_debug_config,
                "name": "scene-api-tool",
                "tags": [],
            }
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("scene_id", serializer.errors)

    def test_scene_tool_update_serializer_keeps_scene_id(self):
        serializer = SceneScopeToolUpdateRequestSerializer(
            data={
                "uid": self.sql_tool.uid,
                "tags": [],
                "scene_id": self.scene_id,
            }
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["scene_id"], self.scene_id)

    def _tool_create_payload(self, name):
        return {
            "name": name,
            "namespace": "default_ns",
            "tool_type": ToolTypeEnum.DATA_SEARCH.value,
            "data_search_config_type": DataSearchConfigTypeEnum.SQL.value,
            "config": {
                "sql": "select * from test",
                "referenced_tables": [],
                "input_variable": [],
                "output_fields": [],
            },
            "description": "desc",
            "tags": [],
        }

    def test_create_scene_scope_tool_rejects_disabled_scene(self):
        self.scene.status = SceneStatus.DISABLED
        self.scene.save(update_fields=["status"])

        with self.assertRaisesMessage(Exception, "scene_id 不存在、已删除或已停用"):
            CreateSceneScopeTool().request(
                {
                    **self._tool_create_payload("disabled-scene-scope-tool"),
                    "scene_id": self.scene_id,
                }
            )

    def test_create_platform_scene_tool_allows_disabled_specific_scene_visibility(self):
        self.scene.status = SceneStatus.DISABLED
        self.scene.save(update_fields=["status"])

        tool = CreatePlatformSceneTool().request(
            {
                **self._tool_create_payload("disabled-platform-tool"),
                "visibility": {
                    "visibility_type": VisibilityScope.SPECIFIC_SCENES,
                    "scene_ids": [self.scene_id],
                    "system_ids": [],
                },
            }
        )

        self.assertTrue(
            ResourceBindingScene.objects.filter(binding__resource_id=tool["uid"], scene_id=self.scene_id).exists()
        )

    def test_update_platform_scene_tool_allows_disabled_specific_scene_visibility(self):
        binding = ResourceBinding.objects.get(
            resource_type=ResourceVisibilityType.TOOL,
            resource_id=self.sql_tool.uid,
            binding_type=BindingType.PLATFORM_BINDING,
        )
        self.scene.status = SceneStatus.DISABLED
        self.scene.save(update_fields=["status"])

        UpdatePlatformSceneTool().request(
            {
                "uid": self.sql_tool.uid,
                "name": self.sql_tool.name,
                "description": "disabled scene visibility",
                "tags": [],
                "visibility": {
                    "visibility_type": VisibilityScope.SPECIFIC_SCENES,
                    "scene_ids": [self.scene_id],
                    "system_ids": [],
                },
            }
        )

        binding.refresh_from_db()
        self.assertEqual(binding.visibility_type, VisibilityScope.SPECIFIC_SCENES)
        self.assertTrue(binding.binding_scenes.filter(scene_id=self.scene_id).exists())

    @patch.object(Permission, "has_action_any_permission", return_value=True)
    def test_tool_detail(self, _mock_has_action_any_permission):
        tool_detail_resource = GetToolDetail()
        result = tool_detail_resource({"uid": self.sql_tool.uid})

        self.assertEqual(result["uid"], self.sql_tool.uid)
        self.assertEqual(result["name"], "SQL Tool")

        self.assertIsNotNone(result["tags"])
        self.assertIsNotNone(result["strategies"])

        if result["tool_type"] == ToolTypeEnum.DATA_SEARCH.value:
            self.assertIn("sql", result["config"])
            self.assertIn("referenced_tables", result["config"])
            for table in result["config"]["referenced_tables"]:
                self.assertIn("permission", table)

    @patch.object(Permission, "has_action_any_permission", return_value=False)
    def test_tool_detail_masks_sql_config_for_non_manager(self, _mock_has_action_any_permission):
        result = GetToolDetail()({"uid": self.sql_tool.uid})

        self.assertNotIn("sql", result["config"])
        self.assertNotIn("referenced_tables", result["config"])
        self.assertIn("input_variable", result["config"])
        self.assertIn("output_fields", result["config"])
        self.assertIn("default_value_overrides", result["config"])

    @patch.object(Permission, "has_action_any_permission", return_value=False)
    def test_tool_detail_masks_api_config_for_non_platform_manager(self, _mock_has_action_any_permission):
        api_tool = Tool.objects.create(
            uid=str(uuid.uuid4()),
            version=1,
            name="API Tool",
            namespace=self.namespace,
            tool_type=ToolTypeEnum.API.value,
            config={
                "api_config": {
                    "url": "http://example.com/api",
                    "method": "GET",
                    "auth_config": {"method": "none"},
                    "headers": [],
                },
                "input_variable": [],
                "output_config": {"enable_grouping": False, "groups": []},
            },
            is_deleted=False,
            description="API Tool Desc",
            updated_at=timezone.now(),
        )
        ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.TOOL,
            resource_id=api_tool.uid,
            binding_type=BindingType.PLATFORM_BINDING,
            visibility_type=VisibilityScope.ALL_VISIBLE,
        )

        result = GetToolDetail()({"uid": api_tool.uid})

        self.assertNotIn("permission", result)
        self.assertIsNone(result["config"]["api_config"])

    @patch.object(Permission, "is_allowed", return_value=True)
    @patch.object(Permission, "has_action_any_permission", return_value=False)
    def test_tool_detail_scene_api_uses_scene_manager_permission(
        self, _mock_has_action_any_permission, _mock_is_allowed
    ):
        api_scene_tool = Tool.objects.create(
            uid=str(uuid.uuid4()),
            version=1,
            name="Scene API Tool",
            namespace=self.namespace,
            tool_type=ToolTypeEnum.API.value,
            config={
                "api_config": {
                    "url": "http://example.com/scene-api",
                    "method": "GET",
                    "auth_config": {"method": "none"},
                    "headers": [],
                },
                "input_variable": [],
                "output_config": {"enable_grouping": False, "groups": []},
            },
            is_deleted=False,
            description="Scene API Tool Desc",
            updated_at=timezone.now(),
        )
        binding = ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.TOOL,
            resource_id=api_scene_tool.uid,
            binding_type=BindingType.SCENE_BINDING,
        )
        ResourceBindingScene.objects.create(binding=binding, scene_id=self.scene_id)

        result = GetToolDetail()({"uid": api_scene_tool.uid})

        self.assertNotIn("permission", result)
        self.assertIsNotNone(result["config"]["api_config"])

    def _create_smart_page_tool(self):
        smart_page_tool = Tool.objects.create(
            uid=str(uuid.uuid4()),
            version=1,
            name="Smart Page Tool",
            namespace=self.namespace,
            tool_type=ToolTypeEnum.SMART_PAGE.value,
            config={
                "marker_type": "user",
                "property": {"scene_id": self.scene_id},
                "data_sources": [
                    {
                        "name": "user_source",
                        "description": "",
                        "data_source_type": "sql_template",
                        "config": {"sql_template": "SELECT 1"},
                    }
                ],
                "input_variable": [],
                "default_value_overrides": {"scenes": {}, "systems": {}},
                "usage_limits": {"scenes": {}, "systems": {}},
            },
            is_deleted=False,
            description="Smart Page Tool Desc",
            updated_at=timezone.now(),
        )
        ResourceBinding.objects.create(
            resource_type=ResourceVisibilityType.TOOL,
            resource_id=smart_page_tool.uid,
            binding_type=BindingType.PLATFORM_BINDING,
            visibility_type=VisibilityScope.ALL_VISIBLE,
        )
        return smart_page_tool

    @patch.object(Permission, "has_action_any_permission", return_value=False)
    def test_tool_detail_masks_smart_page_config_for_non_manager(self, _mock_has_action_any_permission):
        smart_page_tool = self._create_smart_page_tool()

        result = GetToolDetail()({"uid": smart_page_tool.uid})

        self.assertNotIn("data_sources", result["config"])
        self.assertIn("property", result["config"])
        self.assertIn("input_variable", result["config"])
        self.assertIn("default_value_overrides", result["config"])
        self.assertIn("usage_limits", result["config"])
        self.assertIn("allowed_account_types", result)

    @patch.object(Permission, "has_action_any_permission", return_value=True)
    def test_tool_detail_returns_full_smart_page_config_for_manager(self, _mock_has_action_any_permission):
        smart_page_tool = self._create_smart_page_tool()

        result = GetToolDetail()({"uid": smart_page_tool.uid})

        self.assertIn("data_sources", result["config"])
        self.assertEqual(result["config"]["data_sources"][0]["config"]["sql_template"], "SELECT 1")

    @patch("services.web.tool.resource_execution.ToolExecutorFactory")
    def test_tool_execute_debug_api(self, mock_factory):
        mock_executor = MagicMock()
        mock_result = MagicMock()
        mock_result.model_dump.return_value = {
            "status_code": 200,
            "result": {"message": "ok"},
            "err_type": "none",
            "message": "",
        }
        mock_executor.execute.return_value = mock_result
        mock_factory.return_value.create_from_config.return_value = mock_executor

        request_data = {
            "tool_type": ToolTypeEnum.API.value,
            "config": self.api_debug_config,
            "params": {
                "tool_variables": [{"raw_name": "path_id", "value": "123", "position": ApiVariablePosition.PATH.value}]
            },
        }

        resource = ToolExecuteDebug()
        response = resource(request_data)

        self.assertEqual(response["tool_type"], ToolTypeEnum.API.value)
        self.assertEqual(
            response["data"],
            {"status_code": 200, "result": {"message": "ok"}, "err_type": "none", "message": ""},
        )
        mock_factory.assert_called_once_with(sql_analyzer_cls=SqlQueryAnalysis)
        mock_factory.return_value.create_from_config.assert_called_once_with(
            tool_type=ToolTypeEnum.API.value,
            config=self.api_debug_config,
        )
        mock_executor.execute.assert_called_once_with(request_data["params"])

    @patch("services.web.tool.resource_execution.ToolExecutorFactory")
    def test_tool_execute_debug_not_support(self, mock_factory):
        mock_factory.return_value.create_from_config.side_effect = ToolTypeNotSupport()
        request_data = {
            "tool_type": ToolTypeEnum.BK_VISION.value,
            "config": {"uid": "vision_demo"},
            "params": {},
        }
        resource = ToolExecuteDebug()
        with self.assertRaises(ToolTypeNotSupport):
            resource(request_data)

    def test_tool_execute_debug_smart_page_not_support(self):
        request_data = {
            "tool_type": ToolTypeEnum.SMART_PAGE.value,
            "config": {
                "data_sources": [
                    {
                        "name": "risk_event_source",
                        "data_source_type": "sql_template",
                        "config": {"sql_template": "SELECT 1"},
                    }
                ]
            },
            "params": {
                "data_source_name": "risk_event_source",
                "params": {},
            },
        }
        resource = ToolExecuteDebug()
        with self.assertRaises(ToolTypeNotSupport):
            resource(request_data)


class UserQueryTableAuthCheckTestCase(TestCase):
    def setUp(self):
        self.patcher_auth = mock.patch.object(
            UserAuthBatchCheck,
            "perform_request",
            return_value=[
                {"result": True, "user_id": "test_user", "object_id": "mocked_table1"},
                {"result": False, "user_id": "test_user", "object_id": "mocked_table2"},
            ],
        )
        self.mock_auth_api = self.patcher_auth.start()

    def tearDown(self):
        mock.patch.stopall()

    def test_user_query_table_auth_check(self):
        req_data = {'tables': ['mocked_table1', 'mocked_table2']}
        resource = UserQueryTableAuthCheck()
        actual = resource(req_data)
        expect = [
            {"result": True, "user_id": "test_user", "object_id": "mocked_table1"},
            {"result": False, "user_id": "test_user", "object_id": "mocked_table2"},
        ]
        assert_list_contains(actual, expect)


class ToolEnumMappingTests(TestCase):
    """工具枚举映射功能测试"""

    def setUp(self):
        self.tool_uid = "test_tool_123"
        self.field_name = "status"
        self.collection_id = f"tool_{self.tool_uid}_output_fields_{self.field_name}"

        self.tool = Tool.objects.create(
            uid=self.tool_uid,
            version=1,
            name="Test Tool",
            tool_type=ToolTypeEnum.DATA_SEARCH.value,
            config={
                "sql": "SELECT 1",
                "referenced_tables": [{"table_name": "test"}],
                "input_variable": [
                    {
                        "raw_name": "param",
                        "display_name": "Parameter",
                        "required": False,
                        "field_category": FieldCategory.INPUT.value,
                    }
                ],
                "output_fields": [
                    {
                        "raw_name": self.field_name,
                        "display_name": "Status",
                        "enum_mappings": {"mappings": [{"key": "1", "name": "Active"}]},
                    }
                ],
            },
        )

        # 创建关联的DataSearchToolConfig
        DataSearchToolConfig.objects.create(
            tool=self.tool, data_search_config_type=DataSearchConfigTypeEnum.SQL.value, sql="SELECT 1"
        )

        # Mock配置
        self.mock_meta = MagicMock()
        self.mock_meta.batch_update_enum_mappings.return_value = None
        self.mock_meta.get_enum_mapping_by_collection_keys.return_value = [
            {"collection_id": self.collection_id, "key": "1", "name": "Active"},
            {"collection_id": "invalid", "key": "99", "name": None},
        ]
        self.mock_meta.get_enum_mapping_by_collection.return_value = [
            {"key": "1", "name": "Active"},
            {"key": "0", "name": "Inactive"},
        ]

        # 手动替换资源中的meta引用
        from services.web.tool import resources

        self.original_meta = resources.resource.meta
        resources.resource.meta = self.mock_meta

    def tearDown(self):
        # 恢复原始meta引用
        from services.web.tool import resources

        resources.resource.meta = self.original_meta

    def test_create_tool_generates_enum_mapping(self):
        """测试创建工具时自动生成枚举映射"""
        test_data = {
            "uid": "new_tool_456",
            "version": 1,  # 必须包含version
            "name": "New SQL Tool",
            "namespace": "default",
            "tool_type": ToolTypeEnum.DATA_SEARCH.value,
            "data_search_config_type": DataSearchConfigTypeEnum.SQL.value,
            "config": {
                "sql": "SELECT * FROM test",
                "referenced_tables": [{"table_name": "test_table"}],
                "input_variable": [
                    {
                        "raw_name": "param",
                        "display_name": "Parameter",
                        "required": False,
                        "field_category": FieldCategory.INPUT.value,
                    }
                ],
                "output_fields": [
                    {
                        "raw_name": "status",
                        "display_name": "Status",
                        "enum_mappings": {"mappings": [{"key": "1", "name": "Active"}]},
                    }
                ],
            },
        }

        # 使用patch避免实际数据库操作
        with patch('services.web.tool.tool._create_sql_tool') as mock_create_sql:
            mock_create_sql.return_value = MagicMock(uid="new_tool_456")
            CreateTool().perform_request(test_data)

            # 验证枚举映射参数
            self.mock_meta.batch_update_enum_mappings.assert_called_once_with(
                collection_id="tool_new_tool_456_output_fields_status",
                mappings=[{"key": "1", "name": "Active"}],
                related_object_id="new_tool_456",
                related_type="tool",
            )

    def test_update_tool_syncs_enum_mapping(self):
        """测试更新工具配置时同步枚举映射"""
        new_mappings = [{"key": "2", "name": "Pending"}]

        # 使用patch模拟工具查询
        with patch('services.web.tool.models.Tool.last_version_tool', return_value=self.tool):
            UpdateTool().perform_request(
                {
                    "uid": self.tool_uid,
                    "version": 2,  # 更新版本号
                    "config": {
                        "sql": "SELECT 2",
                        "referenced_tables": [],
                        "input_variable": [],
                        "output_fields": [
                            {
                                "raw_name": self.field_name,
                                "display_name": "Status",
                                "enum_mappings": {"mappings": new_mappings},
                            }
                        ],
                    },
                    "tags": [],
                }
            )

        # 验证枚举更新
        self.mock_meta.batch_update_enum_mappings.assert_called_with(
            collection_id=self.collection_id,
            mappings=new_mappings,
            related_object_id=self.tool_uid,
            related_type="tool",
        )

    def test_delete_tool_cleans_enum_mapping(self):
        """测试删除工具时清理关联枚举映射"""
        # 模拟存在关联枚举
        self.mock_meta.get_enum_mappings_relation.return_value = [self.collection_id]

        DeleteTool().perform_request({"uid": self.tool_uid})

        # 验证枚举集合被清空
        self.mock_meta.batch_update_enum_mappings.assert_called_with(
            collection_id=self.collection_id, mappings=[], related_object_id=self.tool_uid, related_type="tool"
        )

    def test_query_enum_by_keys(self):
        """测试按Key查询枚举值"""
        test_keys = [{"collection_id": self.collection_id, "key": "1"}, {"collection_id": "invalid", "key": "99"}]

        results = GetToolEnumMappingByCollectionKeys().perform_request(
            {"collection_keys": test_keys, "related_object_id": self.tool_uid}
        )

        # 验证返回结构
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["name"], "Active")
        self.assertIsNone(results[1]["name"])

    def test_query_all_enum_in_collection(self):
        """测试获取集合内所有枚举值"""
        results = GetToolEnumMappingByCollection().perform_request(
            {"collection_id": self.collection_id, "related_object_id": self.tool_uid}
        )

        # 验证返回数据完整性
        self.assertEqual(len(results), 2)
        self.assertEqual({r["key"] for r in results}, {"0", "1"})


class ApiToolResourceTestCase(TestCase):
    def setUp(self):
        self.uid = "api_tool_test_uid"
        self.tool_type = ToolTypeEnum.API.value

        # Base configuration for API tool
        self.api_config_data = {
            "api_config": {
                "url": "http://example.com/api",
                "method": "GET",
                "auth_config": {"method": "none"},
                "headers": [{"key": "Content-Type", "value": "application/json"}],
            },
            "input_variable": [
                {
                    "raw_name": "query_param",
                    "var_name": "query_param",
                    "display_name": "Query Param",
                    "description": "A query parameter",
                    "required": True,
                    "field_category": FieldCategory.INPUT.value,
                    "is_show": True,
                    "position": ApiVariablePosition.QUERY.value,
                },
                # New Time Range Variable (Required, Query Position)
                {
                    "raw_name": "time_range_required",
                    "var_name": "time_range_required",
                    "display_name": "Time Range Required",
                    "description": "A required time range parameter",
                    "required": True,
                    "field_category": FieldCategory.TIME_RANGE_SELECT.value,
                    "is_show": True,
                    "position": ApiVariablePosition.QUERY.value,
                    "split_config": {"start_field": "start_ts", "end_field": "end_ts"},
                },
                # New Time Range Variable (Optional, Body Position)
                {
                    "raw_name": "time_range_optional",
                    "var_name": "time_range_optional",
                    "display_name": "Time Range Optional",
                    "description": "An optional time range parameter",
                    "required": False,
                    "field_category": FieldCategory.TIME_RANGE_SELECT.value,
                    "is_show": True,
                    "position": ApiVariablePosition.BODY.value,
                    "split_config": {"start_field": "body_start", "end_field": "body_end"},
                },
                # Path Variable
                {
                    "raw_name": "path_id",
                    "var_name": "path_id",
                    "display_name": "Path ID",
                    "description": "An ID in path",
                    "required": True,
                    "field_category": FieldCategory.NUMBER_INPUT.value,
                    "is_show": True,
                    "position": ApiVariablePosition.PATH.value,
                },
                # Body Variable
                {
                    "raw_name": "body_data",
                    "var_name": "body_data",
                    "display_name": "Body Data",
                    "description": "Data in body",
                    "required": False,
                    "field_category": FieldCategory.INPUT.value,
                    "is_show": True,
                    "position": ApiVariablePosition.BODY.value,
                },
            ],
            "output_config": {
                "enable_grouping": True,
                "enable_pagination": True,
                "pagination_config": [
                    {
                        "list_field": {
                            "json_path": "data.list",
                            "raw_name": "list",
                            "display_name": "List",
                            "description": "Data list",
                        },
                        "total_field": {
                            "json_path": "data.total",
                            "raw_name": "total",
                            "display_name": "Total",
                            "description": "Total count",
                        },
                        "page_param": {"raw_name": "page_num", "var_name": "pageNum"},
                        "page_size_param": {"raw_name": "page_size", "var_name": "pageSize"},
                        "default_page": 1,
                        "default_page_size": 10,
                        "position": ApiVariablePosition.QUERY.value,
                    }
                ],
                "groups": [
                    {
                        "name": "Default Group",
                        "is_group": True,
                        "output_fields": [
                            # 1. Top level field with enum mapping
                            {
                                "json_path": "status",
                                "raw_name": "status",
                                "display_name": "Status",
                                "description": "Status field",
                                "field_config": {"field_type": "kv"},
                                "enum_mappings": {"mappings": [{"key": "1", "name": "Active"}]},
                            },
                            # 2. Nested table field with sub-field enum mapping
                            {
                                "json_path": "items",
                                "raw_name": "items",
                                "display_name": "Items List",
                                "description": "List of items",
                                "field_config": {
                                    "field_type": ApiOutputFieldType.TABLE.value,
                                    "output_fields": [
                                        {
                                            "json_path": "type",
                                            "raw_name": "item_type",
                                            "display_name": "Item Type",
                                            "description": "Type of item",
                                            "enum_mappings": {"mappings": [{"key": "A", "name": "Type A"}]},
                                        }
                                    ],
                                },
                            },
                        ],
                    }
                ],
            },
        }

        # Mock resource.meta
        self.mock_meta = MagicMock()
        self.mock_meta.batch_update_enum_mappings.return_value = None

        # Manual patch
        from services.web.tool import resources

        self.original_meta = resources.resource.meta
        resources.resource.meta = self.mock_meta

    def tearDown(self):
        from services.web.tool import resources

        resources.resource.meta = self.original_meta

    def test_create_api_tool_with_new_fields(self):
        """Test that creating an API tool with split_config and enable_grouping works"""
        data = {
            "uid": self.uid,
            "name": "Test API Tool",
            "namespace": "default",
            "tool_type": self.tool_type,
            "config": self.api_config_data,
            "description": "Test Description",
            "tags": [],
            "version": 1,
        }

        with patch('services.web.tool.resources.get_request_username', return_value="admin"):
            result = CreateTool()(data)

        tool = Tool.objects.get(uid=result['uid'], version=result['version'])

        # Verify split_config
        input_vars = tool.config['input_variable']
        time_range_var = next(v for v in input_vars if v['raw_name'] == 'time_range_required')
        self.assertEqual(time_range_var['split_config']['start_field'], 'start_ts')
        self.assertEqual(time_range_var['split_config']['end_field'], 'end_ts')

        # Verify enable_grouping
        output_config = tool.config['output_config']
        self.assertTrue(output_config['enable_grouping'])
        self.assertTrue(output_config["enable_pagination"])
        self.assertEqual(output_config["pagination_config"][0]["list_field"]["json_path"], "data.list")
        self.assertEqual(output_config["pagination_config"][0]["total_field"]["json_path"], "data.total")
        self.assertEqual(output_config["pagination_config"][0]["page_param"]["raw_name"], "page_num")
        self.assertEqual(output_config["pagination_config"][0]["page_param"]["var_name"], "pageNum")
        self.assertEqual(output_config["pagination_config"][0]["page_size_param"]["raw_name"], "page_size")
        self.assertEqual(output_config["pagination_config"][0]["page_size_param"]["var_name"], "pageSize")
        self.assertEqual(output_config["pagination_config"][0]["default_page"], 1)
        self.assertEqual(output_config["pagination_config"][0]["default_page_size"], 10)
        self.assertEqual(output_config["pagination_config"][0]["position"], ApiVariablePosition.QUERY.value)

        # Verify enum mapping calls still work
        self.assertEqual(self.mock_meta.batch_update_enum_mappings.call_count, 2)

        status_key = hashlib.md5(b'Default Group-status-status').hexdigest()
        item_type_key = hashlib.md5(b'Default Group-type-item_type').hexdigest()

        self.mock_meta.batch_update_enum_mappings.assert_any_call(
            collection_id=f"tool_{tool.uid}_output_fields_{status_key}",
            mappings=[{"key": "1", "name": "Active"}],
            related_object_id=tool.uid,
            related_type="tool",
        )

        self.mock_meta.batch_update_enum_mappings.assert_any_call(
            collection_id=f"tool_{tool.uid}_output_fields_{item_type_key}",
            mappings=[{"key": "A", "name": "Type A"}],
            related_object_id=tool.uid,
            related_type="tool",
        )

    def test_create_api_tool_rejects_enabled_pagination_without_config(self):
        """Test that enabled pagination requires at least one pagination config."""
        data = {
            "uid": self.uid,
            "name": "Test API Tool",
            "namespace": "default",
            "tool_type": self.tool_type,
            "config": deepcopy(self.api_config_data),
            "description": "Test Description",
            "tags": [],
            "version": 1,
        }
        data["config"]["output_config"]["enable_pagination"] = True
        data["config"]["output_config"]["pagination_config"] = []

        with patch('services.web.tool.resources.get_request_username', return_value="admin"):
            with self.assertRaises(Exception):
                CreateTool()(data)

    def test_create_api_tool_rejects_pagination_param_conflicting_with_input_raw_name(self):
        """Test that pagination params cannot reuse input variable raw_name."""
        data = {
            "uid": self.uid,
            "name": "Test API Tool",
            "namespace": "default",
            "tool_type": self.tool_type,
            "config": deepcopy(self.api_config_data),
            "description": "Test Description",
            "tags": [],
            "version": 1,
        }
        data["config"]["output_config"]["enable_pagination"] = True
        data["config"]["output_config"]["pagination_config"] = [
            {
                "list_field": {
                    "json_path": "data.list",
                    "raw_name": "list",
                    "display_name": "List",
                    "description": "",
                },
                "total_field": {
                    "json_path": "data.total",
                    "raw_name": "total",
                    "display_name": "Total",
                    "description": "",
                },
                "page_param": {"raw_name": "query_param", "var_name": "pageNum"},
                "page_size_param": {"raw_name": "page_size", "var_name": "pageSize"},
                "default_page": 1,
                "default_page_size": 10,
                "position": ApiVariablePosition.QUERY.value,
            }
        ]

        with patch('services.web.tool.resources.get_request_username', return_value="admin"):
            with self.assertRaises(Exception):
                CreateTool()(data)

    def test_create_api_tool_rejects_duplicate_pagination_param_raw_name(self):
        """Test that pagination param raw_name must be unique."""
        data = {
            "uid": self.uid,
            "name": "Test API Tool",
            "namespace": "default",
            "tool_type": self.tool_type,
            "config": deepcopy(self.api_config_data),
            "description": "Test Description",
            "tags": [],
            "version": 1,
        }
        data["config"]["output_config"]["enable_pagination"] = True
        data["config"]["output_config"]["pagination_config"] = [
            {
                "list_field": {
                    "json_path": "data.list",
                    "raw_name": "list",
                    "display_name": "List",
                    "description": "",
                },
                "total_field": {
                    "json_path": "data.total",
                    "raw_name": "total",
                    "display_name": "Total",
                    "description": "",
                },
                "page_param": {"raw_name": "page", "var_name": "pageNum"},
                "page_size_param": {"raw_name": "page", "var_name": "pageSize"},
                "default_page": 1,
                "default_page_size": 10,
                "position": ApiVariablePosition.QUERY.value,
            }
        ]

        with patch('services.web.tool.resources.get_request_username', return_value="admin"):
            with self.assertRaises(Exception):
                CreateTool()(data)

    def test_update_api_tool_syncs_enum_mappings(self):
        """Test that updating an API tool re-syncs enum mappings"""
        # First create the tool
        Tool.objects.create(
            uid=self.uid,
            version=1,
            name="Original Tool",
            namespace="default",
            tool_type=ToolTypeEnum.API.value,
            config=ApiToolConfig.model_validate(self.api_config_data).model_dump(),
            created_by="admin",
        )

        # Prepare update data with modified enum mappings
        new_config_data = deepcopy(self.api_config_data)
        # Modify 'status' mapping
        new_config_data['output_config']['groups'][0]['output_fields'][0]['enum_mappings']['mappings'] = [
            {"key": "1", "name": "Active"},
            {"key": "0", "name": "Inactive"},
        ]

        update_data = {"uid": self.uid, "config": new_config_data, "tags": []}

        self.mock_meta.reset_mock()

        with patch('services.web.tool.resources.get_request_username', return_value="admin"):
            result = UpdateTool()(update_data)

        self.assertEqual(result['version'], 2)

        status_key = hashlib.md5(b'Default Group-status-status').hexdigest()

        self.mock_meta.batch_update_enum_mappings.assert_any_call(
            collection_id=f"tool_{self.uid}_output_fields_{status_key}",
            mappings=[{"key": "1", "name": "Active"}, {"key": "0", "name": "Inactive"}],
            related_object_id=self.uid,
            related_type="tool",
        )

    def test_update_api_tool_persists_pagination_config(self):
        """Test that updating an API tool persists pagination config in the new version."""
        Tool.objects.create(
            uid=self.uid,
            version=1,
            name="Original Tool",
            namespace="default",
            tool_type=ToolTypeEnum.API.value,
            config=ApiToolConfig.model_validate(self.api_config_data).model_dump(),
            created_by="admin",
        )

        new_config_data = deepcopy(self.api_config_data)
        new_config_data["output_config"]["enable_pagination"] = True
        new_config_data["output_config"]["pagination_config"] = [
            {
                "list_field": {
                    "json_path": "data.list",
                    "raw_name": "list",
                    "display_name": "List",
                    "description": "",
                },
                "total_field": {
                    "json_path": "data.total",
                    "raw_name": "total",
                    "display_name": "Total",
                    "description": "",
                },
                "page_param": {"raw_name": "page_num", "var_name": "pageNum"},
                "page_size_param": {"raw_name": "page_size", "var_name": "pageSize"},
                "default_page": 1,
                "default_page_size": 10,
                "position": ApiVariablePosition.QUERY.value,
            }
        ]

        update_data = {"uid": self.uid, "config": new_config_data, "tags": []}

        with patch('services.web.tool.resources.get_request_username', return_value="admin"):
            result = UpdateTool()(update_data)

        self.assertEqual(result["version"], 2)
        tool = Tool.objects.get(uid=self.uid, version=2)
        output_config = tool.config["output_config"]
        self.assertTrue(output_config["enable_pagination"])
        self.assertEqual(output_config["pagination_config"][0]["page_param"]["var_name"], "pageNum")
