# -*- coding: utf-8 -*-
import re
from pathlib import Path

import yaml
from django.test import SimpleTestCase

BACKEND_DIR = Path(__file__).resolve().parents[2]

EXPECTED_MCP_RESOURCES = {
    "mcp_retrieve_risk": ("/mcp/risks/{risk_id}/", "get", "/api/v1/mcp_user/risk/{risk_id}/"),
    "mcp_retrieve_risk_strategy_info": (
        "/mcp/risks/{risk_id}/strategy_info/",
        "get",
        "/api/v1/mcp_user/risk/{risk_id}/strategy_info/",
    ),
    "mcp_list_risk_event": ("/mcp/risks/events/", "get", "/api/v1/mcp_user/event/"),
    "mcp_list_analyse_report_risk": (
        "/mcp/analyse_reports/{report_id}/risks/",
        "post",
        "/api/v1/mcp_user/analyse_report/{report_id}/risks/",
    ),
    "mcp_execute_tool": (
        "/mcp/{namespace}/tools/{uid}/execute/",
        "post",
        "/api/v1/namespaces/{namespace}/mcp_user/tool/{uid}/execute/",
    ),
    "mcp_get_tool_detail_by_name": (
        "/mcp/{namespace}/tools/detail_by_name/",
        "get",
        "/api/v1/namespaces/{namespace}/mcp_user/tool/detail_by_name/",
    ),
}

MCP_SCHEMA_SOURCES = {
    "mcp_retrieve_risk": "retrieve_risk",
    "mcp_retrieve_risk_strategy_info": "retrieve_risk_strategy_info",
    "mcp_list_risk_event": "list_risk_event_apigw",
    "mcp_list_analyse_report_risk": "list_analyse_report_risk_apigw",
    "mcp_execute_tool": "execute_tool",
    "mcp_get_tool_detail_by_name": "get_tool_detail_by_name",
}

MCP_PATH_PARAMETER_ALIASES = {
    "mcp_retrieve_risk": {"id": "risk_id"},
    "mcp_retrieve_risk_strategy_info": {"id": "risk_id"},
}

APPLICATION_TOOL_RESOURCES = (
    ("/{namespace}/tools/{uid}/execute/", "post"),
    ("/tools/detail_by_name/", "get"),
)
LOG_ANALYSIS_MCP_RESOURCES = {
    "mcp_get_log_field_metadata",
    "mcp_search_logs",
    "mcp_aggregate_logs",
}

AUDIT_META_MCP_RESOURCES = {
    "mcp_list_audit_systems": "/mcp/meta/systems/",
    "mcp_get_audit_system_detail": "/mcp/meta/system_detail/",
    "mcp_list_system_actions": "/mcp/meta/actions/",
    "mcp_list_system_resource_types": "/mcp/meta/resource_types/",
}

AUDIT_SCENE_MCP_RESOURCES = {
    "mcp_list_audit_scenes": "scenes",
    "mcp_get_audit_scene_details": "scene_details",
}
AUDIT_RISK_MCP_RESOURCES = {
    "mcp_get_risk_overview": "overview",
    "mcp_list_risks": "list_risks",
    "mcp_get_risk_details": "details",
    "mcp_get_risk_reports": "reports",
    "mcp_list_risk_events": "events",
    "mcp_get_risk_strategy_contexts": "strategy_contexts",
}

# 仅允许完全由用户态资源组成的工具集以本人身份调用。
USER_IDENTITY_MCP_SERVERS = {"audit-log-analysis", "audit-meta", "audit-risk"}


class TestMCPUserAPIGWConfig(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.resources = yaml.safe_load((BACKEND_DIR / "support-files/apigw/resources.yaml").read_text(encoding="utf-8"))

    def test_all_mcp_resources_require_app_user_and_resource_permission(self):
        for operation_id, (path, method, backend_path) in EXPECTED_MCP_RESOURCES.items():
            operation = self.resources["paths"][path][method]

            self.assertEqual(operation["operationId"], operation_id)
            config = operation["x-bk-apigateway-resource"]
            self.assertTrue(config["isPublic"])
            self.assertTrue(config["allowApplyPermission"])
            self.assertEqual(config["backend"]["path"], backend_path)
            self.assertTrue(config["authConfig"]["appVerifiedRequired"])
            self.assertTrue(config["authConfig"]["userVerifiedRequired"])
            self.assertTrue(config["authConfig"]["resourcePermissionRequired"])

    def test_application_tool_resources_require_app_permission(self):
        for path, method in APPLICATION_TOOL_RESOURCES:
            config = self.resources["paths"][path][method]["x-bk-apigateway-resource"]

            self.assertFalse(config["isPublic"])
            self.assertTrue(config["authConfig"]["appVerifiedRequired"])
            self.assertFalse(config["authConfig"]["userVerifiedRequired"])

    def test_operation_ids_are_unique(self):
        operation_ids = [
            operation["operationId"]
            for methods in self.resources["paths"].values()
            for operation in methods.values()
            if isinstance(operation, dict) and "operationId" in operation
        ]

        self.assertEqual(len(operation_ids), len(set(operation_ids)))

    def test_mcp_schema_keeps_legacy_resource_contract(self):
        """用户态 MCP 不得缩减既有 Agent 可见的请求和响应结构。"""
        operations = self._get_operations()

        for mcp_operation_id, legacy_operation_id in MCP_SCHEMA_SOURCES.items():
            legacy_operation = operations[legacy_operation_id]
            mcp_operation = operations[mcp_operation_id]

            self.assertEqual(mcp_operation["responses"], legacy_operation["responses"])

            legacy_parameters = {
                (parameter["in"], parameter["name"]): self._without_description(parameter)
                for parameter in legacy_operation["parameters"]
            }
            mcp_parameters = {
                (parameter["in"], parameter["name"]): self._without_description(parameter)
                for parameter in mcp_operation["parameters"]
            }
            for parameter_key, legacy_parameter in legacy_parameters.items():
                parameter_key = (
                    parameter_key[0],
                    MCP_PATH_PARAMETER_ALIASES.get(mcp_operation_id, {}).get(parameter_key[1], parameter_key[1]),
                )
                if parameter_key[1] != legacy_parameter["name"]:
                    legacy_parameter = {**legacy_parameter, "name": parameter_key[1]}
                self.assertEqual(mcp_parameters[parameter_key], legacy_parameter)

        detail_parameters = {
            (parameter["in"], parameter["name"]): parameter
            for parameter in operations["mcp_get_tool_detail_by_name"]["parameters"]
        }
        self.assertIn(("path", "namespace"), detail_parameters)
        self.assertNotIn(("query", "lite_mode"), detail_parameters)

    def test_mcp_execute_tool_describes_risk_drill_required_context(self):
        """MCP 必须区分普通直调和风险策略字段下钻。"""
        operations = self._get_operations()
        execute_operation = operations["mcp_execute_tool"]
        strategy_operation = operations["mcp_retrieve_risk_strategy_info"]

        self.assertIn("默认直接执行", execute_operation["description"])
        self.assertIn("drill_config.tool.uid", execute_operation["description"])
        self.assertIn("仅 params.tool_variables 非空不代表风险下钻", execute_operation["description"])
        self.assertIn("必须同时传入", execute_operation["description"])
        self.assertIn("mcp_retrieve_risk", strategy_operation["description"])
        self.assertIn("event_time/event_end_time", strategy_operation["description"])

        body_schema = next(
            parameter["schema"] for parameter in execute_operation["parameters"] if parameter["in"] == "body"
        )
        for field_name in (
            "caller_resource_type",
            "caller_resource_id",
            "drill_field",
            "event_start_time",
            "event_end_time",
        ):
            self.assertIn("普通工具执行不得传", body_schema["properties"][field_name]["description"])

    def test_all_audit_report_servers_use_new_mcp_resources(self):
        definition = self._load_definition()

        for stage in definition["stages"]:
            server = next(server for server in stage["mcp_servers"] if server["name"] == "audit-report")
            self.assertEqual(set(server["resource_names"]), set(EXPECTED_MCP_RESOURCES))

    def test_all_log_analysis_servers_expose_only_log_analysis_resources(self):
        definition = self._load_definition()

        for stage in definition["stages"]:
            server = next(
                (server for server in stage["mcp_servers"] if server["name"] == "audit-log-analysis"),
                None,
            )
            self.assertIsNotNone(server, stage["name"])
            self.assertEqual(set(server["resource_names"]), LOG_ANALYSIS_MCP_RESOURCES)

    def test_all_audit_meta_servers_expose_only_meta_resources(self):
        definition = self._load_definition()

        for stage in definition["stages"]:
            server = next(
                (server for server in stage["mcp_servers"] if server["name"] == "audit-meta"),
                None,
            )
            self.assertIsNotNone(server, stage["name"])
            self.assertEqual(
                set(server["resource_names"]), set(AUDIT_META_MCP_RESOURCES) | set(AUDIT_SCENE_MCP_RESOURCES)
            )

    def test_read_only_scene_and_risk_resources(self):
        for stage in self._load_definition()["stages"]:
            server = next(server for server in stage["mcp_servers"] if server["name"] == "audit-risk")
            self.assertEqual(set(server["resource_names"]), set(AUDIT_RISK_MCP_RESOURCES))
        for group, prefix, tools in (
            ("meta", "meta", AUDIT_SCENE_MCP_RESOURCES),
            ("risk", "risks", AUDIT_RISK_MCP_RESOURCES),
        ):
            for operation_id, endpoint in tools.items():
                with self.subTest(operation_id=operation_id):
                    methods = self.resources["paths"][f"/mcp/{group}/{endpoint}/"]
                    self.assertEqual(set(methods), {"post"})
                    operation = methods["post"]
                    self.assertEqual(operation["operationId"], operation_id)
                    config = operation["x-bk-apigateway-resource"]
                    self.assertEqual(config["backend"]["path"], f"/api/v1/mcp_user/{prefix}/{endpoint}/")
                    self.assertEqual(config["backend"]["method"], "post")
                    self.assertTrue(config["isPublic"] and config["allowApplyPermission"])
                    for flag in ("appVerifiedRequired", "userVerifiedRequired", "resourcePermissionRequired"):
                        self.assertTrue(config["authConfig"][flag])
                    (body,) = operation["parameters"]
                    self.assertEqual(body["in"], "body")
                    self.assertFalse(body["schema"]["additionalProperties"])
                    self.assertNotIn("namespace", body["schema"]["properties"])

    def test_risk_strategy_summary_and_field_bindings(self):
        operations = self._get_operations()
        details = operations["mcp_get_risk_details"]["responses"]["200"]["schema"]["properties"]["data"]
        self.assertNotIn("strategy_rule_name", details["properties"]["items"]["items"]["properties"])

        contexts = operations["mcp_get_risk_strategy_contexts"]["responses"]["200"]["schema"]["properties"]["data"]
        strategy = contexts["properties"]["strategies"]["items"]["properties"]
        self.assertNotIn("description", strategy)
        for group in (
            "risk_meta_field_config",
            "event_basic_field_configs",
            "event_data_field_configs",
            "event_evidence_field_configs",
        ):
            with self.subTest(group=group):
                field = strategy[group]["items"]["properties"]
                self.assertIn("description", field)
                binding = field["drill_config"]["items"]["properties"]
                self.assertEqual(set(binding), {"drill_name", "tool_name", "tool_type", "tool", "config"})
                self.assertEqual(set(binding["tool"]["properties"]), {"uid", "version"})

    def test_audit_meta_resources_use_user_gateway_backend(self):
        """audit-meta 既有系统元数据工具均为 POST、用户态校验并指向默认命名空间后端。"""
        for operation_id, path in AUDIT_META_MCP_RESOURCES.items():
            with self.subTest(operation_id=operation_id):
                operation = self.resources["paths"][path]["post"]

                self.assertEqual(operation["operationId"], operation_id)
                config = operation["x-bk-apigateway-resource"]
                self.assertTrue(config["isPublic"])
                self.assertTrue(config["authConfig"]["appVerifiedRequired"])
                self.assertTrue(config["authConfig"]["userVerifiedRequired"])
                self.assertTrue(config["authConfig"]["resourcePermissionRequired"])
                self.assertEqual(
                    config["backend"]["path"],
                    f"/api/v1/meta/namespaces/default/mcp_user/meta/{path.rsplit('/', 2)[-2]}/",
                )
                self.assertEqual(operation["parameters"][0]["in"], "body")

    def test_log_tools_hide_namespace_without_legacy_or_alias_resources(self):
        """日志分析只保留三个原 operationId，不暴露 namespace 或兼容别名。"""
        operations = self._get_operations()
        for endpoint, operation_id in zip(
            ("field_metadata", "search", "aggregate"),
            ("mcp_get_log_field_metadata", "mcp_search_logs", "mcp_aggregate_logs"),
        ):
            with self.subTest(endpoint=endpoint):
                self.assertNotIn(f"/mcp/{{namespace}}/logs/{endpoint}/", self.resources["paths"])
                self.assertNotIn(operation_id + "_default", operations)
                current = self.resources["paths"][f"/mcp/logs/{endpoint}/"]["post"]
                self.assertEqual(current["operationId"], operation_id)
                self.assertEqual([p["in"] for p in current["parameters"]], ["body"])
                self.assertEqual(
                    current["x-bk-apigateway-resource"]["backend"]["path"],
                    f"/api/v1/query/namespaces/default/mcp_user/logs/{endpoint}/",
                )

    def test_mcp_servers_are_public(self):
        definition = self._load_definition()

        for stage in definition["stages"]:
            for server in stage["mcp_servers"]:
                self.assertTrue(server["is_public"])

    def test_statistics_server_is_removed(self):
        """统计 Agent 改用 audit-log-analysis 并在 Agent 侧限定工具，不再单独维护工具集。"""
        definition = self._load_definition()

        for stage in definition["stages"]:
            self.assertNotIn("audit-log-statistics", {server["name"] for server in stage["mcp_servers"]})

    def test_user_identity_clients_only_on_user_verified_servers(self):
        """个人 token 与 OAuth2 公开客户端只开在全部工具为用户态的 MCP 上。

        两种模式分别以 personal/public 身份通过应用认证，纯应用态工具开启会导致任意用户越权。
        """
        definition = self._load_definition()
        operations = self._get_operations()

        for stage in definition["stages"]:
            for server in stage["mcp_servers"]:
                with self.subTest(stage=stage["name"], server=server["name"]):
                    expected = server["name"] in USER_IDENTITY_MCP_SERVERS
                    self.assertEqual(server.get("oauth2_personal_client_enabled", False), expected)
                    self.assertEqual(server.get("oauth2_public_client_enabled", False), expected)
                    if not expected:
                        continue
                    for resource_name in server["resource_names"]:
                        auth_config = operations[resource_name]["x-bk-apigateway-resource"]["authConfig"]
                        self.assertTrue(auth_config["userVerifiedRequired"], resource_name)

    def test_resource_change_advances_release_version(self):
        definition = self._load_definition()

        self.assertEqual(definition["release"]["version"], "0.0.33")
        self.assertEqual(definition["release"]["title"], definition["release"]["version"])
        self.assertIn("风险只读分析", definition["release"]["comment"])

    def _get_operations(self):
        return {
            operation["operationId"]: operation
            for methods in self.resources["paths"].values()
            for operation in methods.values()
            if isinstance(operation, dict) and "operationId" in operation
        }

    @staticmethod
    def _without_description(parameter):
        """MCP 可以加强调用说明，但不得变更原有参数结构。"""
        if isinstance(parameter, dict):
            return {
                key: TestMCPUserAPIGWConfig._without_description(value)
                for key, value in parameter.items()
                if key != "description"
            }
        if isinstance(parameter, list):
            return [TestMCPUserAPIGWConfig._without_description(value) for value in parameter]
        return parameter

    @staticmethod
    def _load_definition():
        content = (BACKEND_DIR / "support-files/apigw/definition.yaml").read_text(encoding="utf-8")
        content = re.sub(
            r"\{% for admin in settings\.SYSTEM_ADMIN %\}.*?\{% endfor %\}",
            '      - "admin"',
            content,
            flags=re.DOTALL,
        )
        return yaml.safe_load(content)
