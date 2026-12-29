"""验证新工具的动态定义与静态网关文件一致，不接管旧 MCP 资源。"""

from unittest.mock import patch

import yaml
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase
from pydantic import BaseModel, Field

from apps.audit.management.commands.generate_mcp_resources import (
    RESOURCES,
    generate_sections,
    render_resources,
)
from core.mcp.schema_adapter import inline_schema, swagger_schema
from services.web.risk.mcp_tools.details import RiskDetail
from services.web.risk.mcp_tools.search import ListRisksRequest, RiskListItem


class TestMCPAdapter(SimpleTestCase):
    def test_gateway_contract_matches_live_routes(self):
        content = RESOURCES.read_text(encoding="utf-8")
        self.assertEqual(render_resources(content), content)
        actual = yaml.safe_load(content)
        sections = generate_sections()
        self.assertEqual(len(sections["paths"]), 8)
        for section, entries in sections.items():
            for key, entry in entries.items():
                self.assertEqual(actual[section][key], entry)
        generated = yaml.safe_dump(sections)
        for token in ("anyOf:", "oneOf:", "default: null", "nullable: null", "$defs:"):
            self.assertNotIn(token, generated)
        body = sections["paths"]["/mcp/risk/list_risks/"]["post"]["parameters"][0]["schema"]["properties"]
        self.assertIn("pending_confirm(待确认", body["statuses"]["description"])
        self.assertIn("processed", body["view_type"]["enum"])
        self.assertIn("pushed_unknown", body["bksec_ticket_statuses"]["items"]["enum"])
        self.assertNotIn("enum", body["sort"]["items"])
        self.assertIn("event_data.", body["sort"]["description"])
        self.assertNotIn("enum", body["fields"]["items"])
        self.assertIn("服务端严格校验", body["event_filters"]["items"]["properties"]["value"]["description"])

        source = body["event_filters"]["items"]["properties"]["type"]
        self.assertCountEqual(source["enum"], ["basic_event_field", "event_data_field"])

        details = sections["paths"]["/mcp/risk/details/"]["post"]
        self.assertNotIn("include_report_outline", details["parameters"][0]["schema"]["properties"])
        reports = sections["paths"]["/mcp/risk/reports/"]["post"]
        params = reports["parameters"][0]["schema"]["properties"]
        self.assertEqual(set(params), {"risk_ids", "offset", "limit"})
        self.assertEqual(params["offset"]["default"], 0)
        self.assertEqual(params["limit"]["default"], 12000)

        overview = sections["paths"]["/mcp/risk/overview/"]["post"]
        self.assertNotIn("top_n", overview["parameters"][0]["schema"]["properties"])
        response = overview["responses"]["200"]["schema"]["properties"]["data"]["properties"]
        self.assertNotIn("distributions", response)
        self.assertEqual(set(response["summary"]["properties"]), {"total_risks", "view_counts", "view_counts_note"})

    def test_scene_and_risk_fields_have_descriptions(self):
        """检查生成结果，避免只给外层参数写说明而遗漏嵌套字段。"""

        def check_fields(schema, path):
            for name, field in schema.get("properties", {}).items():
                self.assertTrue(field.get("description", "").strip(), f"{path}.{name}")
                check_fields(field, f"{path}.{name}")
            if "items" in schema:
                check_fields(schema["items"], f"{path}[]")
            if isinstance(schema.get("additionalProperties"), dict):
                check_fields(schema["additionalProperties"], f"{path}.*")

        for endpoint, methods in generate_sections()["paths"].items():
            operation = methods["post"]
            check_fields(operation["parameters"][0]["schema"], endpoint)
            data = operation["responses"]["200"]["schema"]["properties"]["data"]
            check_fields(data, f"{endpoint}.data")

    def test_check_fails_without_rewriting_manual_content(self):
        with patch("apps.audit.management.commands.generate_mcp_resources.RESOURCES") as path:
            path.read_text.return_value = RESOURCES.read_text(encoding="utf-8").replace(
                "operationId: mcp_list_risks", "operationId: changed"
            )
            with self.assertRaises(CommandError):
                call_command("generate_mcp_resources", check=True)
            path.write_text.assert_not_called()

    def test_nullable_risk_level_in_openapi_and_swagger(self):
        levels = ["HIGH", "MIDDLE", "LOW"]
        for model in (RiskListItem, RiskDetail):
            with self.subTest(model=model):
                field = inline_schema(model.model_json_schema(mode="serialization"))["properties"]["risk_level"]
                self.assertEqual(field["type"], "string")
                self.assertTrue(field["nullable"])
                self.assertCountEqual(field["enum"], [*levels, None])
                converted = swagger_schema(field)
                self.assertTrue(converted["x-nullable"])
                self.assertCountEqual(converted["enum"], levels)

        items = inline_schema(ListRisksRequest.model_json_schema())["properties"]["risk_levels"]["items"]
        self.assertNotIn("nullable", items)
        self.assertCountEqual(items["enum"], levels)

    def test_risk_evidence_allows_null_on_a_typed_openapi_branch(self):
        schema = inline_schema(RiskDetail.model_json_schema(mode="serialization"))
        evidence = schema["properties"]["event_evidence"]
        branches = evidence["anyOf"]
        self.assertEqual({item["type"] for item in branches}, {"array", "object", "string"})
        self.assertEqual(sum(bool(item.get("nullable")) for item in branches), 1)
        converted = swagger_schema(evidence)
        self.assertTrue(converted["x-nullable"])
        self.assertNotIn("anyOf", converted)

    def test_openapi_nullable_and_scalar_union(self):
        class Child(BaseModel):
            title: str | None = None
            value: int | str
            count: int = Field(1, gt=0)

        class Parent(BaseModel):
            items: list[Child]

        model = inline_schema(Parent.model_json_schema())
        fields = model["properties"]["items"]["items"]["properties"]
        self.assertTrue(fields["title"]["nullable"])
        self.assertEqual(fields["count"]["minimum"], 0)
        self.assertIs(fields["count"]["exclusiveMinimum"], True)
        self.assertIn("anyOf", fields["value"])
        converted = swagger_schema(model)["properties"]["items"]["items"]["properties"]
        self.assertEqual(converted["title"], {"type": "string", "x-nullable": True})
        self.assertNotIn("type", converted["value"])
        self.assertIn("integer、string", converted["value"]["description"])
