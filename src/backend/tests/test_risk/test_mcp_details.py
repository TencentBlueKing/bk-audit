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

from unittest.mock import PropertyMock, patch

from django.db import connection
from django.db.models import Q
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from pydantic import ValidationError

from apps.permission.handlers.actions import ActionEnum
from services.web.risk.constants import RISK_RENDER_LOCK_KEY
from services.web.risk.handlers.ticket import (
    TICKET_NODE_ACTION_LABELS,
    extract_ticket_node_summary,
)
from services.web.risk.mcp_tools.reports import GetRiskReportsRequest
from services.web.risk.models import (
    Risk,
    RiskExperience,
    RiskReport,
    TicketNode,
    TicketPermission,
    UserType,
)
from services.web.risk.resources.mcp import (
    MCPGetRiskDetails,
    MCPGetRiskReports,
    MCPGetRiskStrategyContexts,
)
from services.web.risk.resources.risk import RetrieveRiskStrategyInfo
from services.web.scene.constants import PanelStatus, ResourceVisibilityType
from services.web.scene.filters import BindingMetadataHelper
from services.web.scene.models import Scene
from services.web.strategy_v2.constants import RiskLevel
from services.web.strategy_v2.models import Strategy, StrategyRule
from services.web.tool.models import Tool
from tests.base import TestCase


class TestMCPRiskDetails(TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch("services.web.risk.resources.mcp.get_request_username", return_value="reader"))
        self.iam = self.enterContext(patch.object(Risk, "iam_risk_filter", return_value=Risk._IAM_ANY_Q))
        self.locks = self.enterContext(patch("services.web.risk.mcp_tools.reports.cache.get_many", return_value={}))
        fields = [
            {
                "field_name": "legacy",
                "enum_mappings": {"mappings": [{"key": "1", "name": "甲"}, {"key": "2", "name": "乙"}]},
            },
            {
                "field_name": "hidden",
                "is_show": False,
                "is_priority": True,
                "drill_config": [{"tool": {"uid": "audit-demo", "version": 1}, "config": [], "drill_name": "示例"}],
            },
        ]
        self.strategy = Strategy.objects.create(
            namespace=self.namespace,
            strategy_name="历史策略",
            event_data_field_configs=fields,
            event_evidence_field_configs=fields,
        )
        self.risk = self.create_risk("first")

    def create_risk(self, risk_id, **kwargs):
        return Risk.objects.create(
            risk_id=risk_id,
            raw_event_id=risk_id,
            strategy=self.strategy,
            event_time=timezone.now(),
            event_content="一二三",
            event_data={"legacy": "甲乙丙", "hidden": "隐藏"},
            event_evidence='[{"legacy":"一二三","hidden":"隐藏"}]',
            **kwargs,
        )

    def test_only_details_load_risk_snapshots(self):
        self.create_risk("second")
        quote = connection.ops.quote_name
        for tool in (MCPGetRiskReports, MCPGetRiskStrategyContexts, MCPGetRiskDetails):
            with self.subTest(tool=tool.__name__):
                with CaptureQueriesContext(connection) as queries:
                    result = tool().request(risk_ids=["first", "second"])
                self.assertEqual(result["returned_count"], 2)
                # 检查整次请求，避免延迟字段在序列化时逐条回查。
                for field in ("event_content", "event_data", "event_evidence"):
                    column = f"{quote(Risk._meta.db_table)}.{quote(field)}"
                    reads = sum(column in query["sql"] for query in queries)
                    self.assertEqual(reads, 1 if tool is MCPGetRiskDetails else 0, field)

    def test_legacy_level_does_not_break_batch_details(self):
        self.create_risk("legacy", risk_level="high")
        result = MCPGetRiskDetails().request(risk_ids=["legacy", "first"])
        self.assertEqual(result["returned_count"], 2)
        self.assertEqual(result["items"][0]["risk_level"], "HIGH")
        self.assertEqual(result["items"][0]["risk_level_label"], str(RiskLevel.HIGH.label))
        self.assertIsNone(result["items"][1]["risk_level"])

    def test_snapshot_and_recent_history(self):
        Strategy._objects.filter(pk=self.strategy.pk).update(is_deleted=True)
        Risk.objects.filter(pk=self.risk.pk).update(strategy_rule_id=9999999)
        RiskExperience.objects.create(risk_id="first", content="经验")
        for i, action in enumerate(["NewRisk", "TransOperator", "CloseRisk", "RiskExperienceRecord", "MisReport"]):
            TicketNode.objects.create(
                risk_id="first",
                operator="operator",
                timestamp=i,
                time=str(i),
                action=action,
                is_test=i == 4,
                process_result={"task_id": "private"},
                extra={"description": "说明", "pa_config": "private"},
            )
        item = MCPGetRiskDetails().request(risk_ids=["first"], ticket_history_limit=2, max_field_length=2)["items"][0]
        self.assertFalse(item["strategy_available"])
        self.assertTrue(item["strategy_deleted"])
        self.assertIsNone(item["strategy_name"])
        self.assertNotIn("strategy_rule_name", item)
        self.assertIsNone(item["scene_id"])
        self.assertEqual(item["event_data"], {"legacy": "甲乙"})
        self.assertEqual(item["event_evidence"], [{"legacy": "一二"}])
        self.assertCountEqual(
            item["truncated_fields"], ["event_data.legacy", "event_evidence[0].legacy", "event_content"]
        )
        self.assertTrue(item["ticket_history_truncated"])
        self.assertEqual([node["action"] for node in item["ticket_history"]], ["TransOperator", "CloseRisk"])
        self.assertEqual(item["ticket_history"][0]["summary"], {"description": "说明"})
        self.assertEqual([row["content"] for row in item["experiences"]], ["经验"])
        self.assertNotIn("private", str(item))
        full = MCPGetRiskDetails().request(
            risk_ids=["first"],
            event_data_mode="all",
            ticket_history_limit=0,
            max_field_length=0,
            include_experiences=False,
        )["items"][0]
        self.assertEqual(full["experiences"], [])
        self.assertEqual(len(full["ticket_history"]), 3)
        self.assertEqual(full["event_data"], self.risk.event_data)
        self.assertEqual(full["truncated_fields"], [])

    def test_ticket_reader_only_receives_risk_page_strategy_fields(self):
        self.iam.return_value = Q(pk__in=[])
        TicketPermission.objects.create(
            risk_id="first", user="reader", action=ActionEnum.LIST_RISK.id, user_type=UserType.OPERATOR
        )
        rule = StrategyRule.objects.create(strategy=self.strategy, rule_name="发现规则")
        Risk.objects.filter(pk="first").update(strategy_rule=rule, current_operator=["reader"])
        Strategy.objects.filter(pk=self.strategy.pk).update(
            description="策略管理说明", risk_guidance="处理指引", event_data_field_configs=[], event_evidence_field_configs=[]
        )
        web = RetrieveRiskStrategyInfo().request(risk_id="first")
        detail = MCPGetRiskDetails().request(risk_ids=["first"])["items"][0]
        context = MCPGetRiskStrategyContexts().request(risk_ids=["first"])["strategies"][0]
        self.assertEqual(detail["strategy_rule_id"], rule.pk)
        self.assertNotIn("strategy_rule_name", detail)
        self.assertNotIn("description", context)
        self.assertTrue(context["strategy_available"])
        for field in ("strategy_name", "strategy_type", "risk_level", "risk_hazard", "risk_guidance"):
            self.assertEqual(context[field], web[field])

    def test_deleted_strategy_does_not_expose_configuration(self):
        Strategy._objects.filter(pk=self.strategy.pk).update(is_deleted=True, risk_guidance="历史指引")
        context = MCPGetRiskStrategyContexts().request(risk_ids=["first"], include_hidden_fields=True)["strategies"][0]
        self.assertFalse(context["strategy_available"])
        self.assertTrue(context["strategy_deleted"])
        self.assertIsNone(context["strategy_name"])
        self.assertIsNone(context["risk_guidance"])
        self.assertEqual(context["event_data_field_configs"], [])
        self.assertEqual(context["event_evidence_field_configs"], [])

    def test_missing_strategy_keeps_snapshot(self):
        Risk.objects.filter(pk="first").update(strategy_id=9999999)
        item = MCPGetRiskDetails().request(risk_ids=["first"], event_data_mode="none")["items"][0]
        self.assertFalse(item["strategy_available"])
        self.assertFalse(item["strategy_deleted"])
        self.assertEqual(item["raw_event_id"], "first")
        self.assertEqual(item["event_data"], {})
        self.assertIsNone(item["event_evidence"])

    def test_ticket_summary_allowlist(self):
        self.assertEqual(len(TICKET_NODE_ACTION_LABELS), 13)
        node = TicketNode(action="WhitelistApply", extra={"whitelist": {"reason": "原因", "itsm_ticket_id": "内部"}})
        self.assertEqual(extract_ticket_node_summary(node), {"reason": "原因"})
        node = TicketNode(action="ForApprove", process_result={"status": {"approve_result": False, "ticket_url": "内部"}})
        self.assertEqual(extract_ticket_node_summary(node), {"approve_result": False})

    @patch("services.web.risk.mcp_tools.reports.report_outline", side_effect=AssertionError)
    def test_default_report_reads_preserve_raw_characters(self, parse_outline):
        originals = {"first": "<h1>中文😀</h1>\r\nEnglish", "second": "# 标题\r\n正文", "empty": ""}
        for risk_id, content in originals.items():
            risk = self.risk if risk_id == "first" else self.create_risk(risk_id)
            RiskReport.objects.create(risk=risk, content=content)

        with patch.object(RiskReport, "content", new_callable=PropertyMock, side_effect=AssertionError):
            details = MCPGetRiskDetails().request(risk_ids=list(originals))["items"]
        self.assertEqual(len(details), len(originals))
        for detail in details:
            summary = detail["report_summary"]
            self.assertTrue(summary["has_report"])
            self.assertEqual(summary["total_length"], len(originals[detail["risk_id"]]))
            self.assertEqual(summary["outline"], [])
            self.assertNotIn("content", summary)

        pages = MCPGetRiskReports().request(risk_ids=list(originals), limit=2)["items"]
        self.assertEqual(len(pages), len(originals))
        for page in pages:
            risk_id = page["risk_id"]
            original = originals[risk_id]
            self.assertEqual(page["content"], original[:2])
            self.assertEqual(page["total_length"], len(original))
            self.assertEqual(page["returned_length"], len(original[:2]))
            self.assertEqual(page["outline"], [])
            self.assertEqual(page["truncated"], bool(original))
            self.assertEqual(page["next_offset"], 2 if original else None)
            if original:
                rest = MCPGetRiskReports().request(risk_ids=[risk_id], offset=page["next_offset"], limit=0)["items"][0]
                self.assertEqual(page["content"] + rest["content"], original)
                self.assertFalse(rest["truncated"])
                self.assertIsNone(rest["next_offset"])
        end = MCPGetRiskReports().request(risk_ids=["first"], offset=len(originals["first"]))["items"][0]
        self.assertEqual(end["content"], "")
        self.assertIsNone(end["next_offset"])
        parse_outline.assert_not_called()

    def test_legacy_markdown_outline_and_character_slices(self):
        self.create_risk("second")
        body = "# 摘要\r\n" + "字" * 12000 + "\n````py\n# 伪标题\n```\n# 仍在代码内\n````\n~~~\n# 伪标题\n~~~\n"
        ending = "## 结论 ##\n正文"
        RiskReport.objects.create(risk=self.risk, content=body + ending)
        self.locks.return_value = {RISK_RENDER_LOCK_KEY.format(risk_id="second"): "running"}
        page, missing = MCPGetRiskReports().request(risk_ids=["first", "second"], include_outline=True)["items"]
        self.assertEqual(page["content"], body[:12000])
        self.assertEqual(page["next_offset"], 12000)
        self.assertTrue(page["truncated"])
        self.assertEqual([h["title"] for h in page["outline"]], ["摘要", "结论"])
        self.assertEqual(page["outline"][1]["offset"], len(body))
        self.assertTrue(missing["report_generating"])
        self.assertFalse(missing["has_report"])
        self.assertEqual(missing["content"], "")
        section = MCPGetRiskReports().request(risk_ids=["first"], section_indices=[1], include_outline=False)["items"][
            0
        ]
        self.assertEqual(section["content"], ending)
        self.assertEqual(section["outline"], [])
        rest = MCPGetRiskReports().request(risk_ids=["first"], offset=12000, limit=0)["items"][0]
        self.assertEqual(page["content"] + rest["content"], body + ending)
        self.assertFalse(rest["truncated"])
        self.assertIsNone(rest["next_offset"])
        detail = MCPGetRiskDetails().request(risk_ids=["first"], include_report_outline=True)["items"][0]
        self.assertEqual(detail["report_summary"]["outline"], page["outline"])
        self.assertNotIn("content", detail["report_summary"])
        summary = MCPGetRiskDetails().request(risk_ids=["first"], include_report_outline=False)["items"][0][
            "report_summary"
        ]
        self.assertEqual(summary["outline"], [])
        self.assertEqual(summary["total_length"], len(body + ending))

    def test_invalid_section_selection(self):
        for extra in ({"limit": 12000}, {"offset": 0}, {"section_indices": []}, {"section_indices": [False]}):
            with self.subTest(extra=extra), self.assertRaises(ValidationError):
                GetRiskReportsRequest.model_validate({"risk_ids": ["first"], "section_indices": [0], **extra})

    def test_scene_filtered_contexts_even_when_hidden_fields_requested(self):
        scene = Scene.objects.create(name="下钻场景")
        Tool.objects.create(
            namespace=self.namespace,
            uid="audit-demo",
            version=1,
            name="示例",
            tool_type="data_search",
            config={"input_variable": [], "output_fields": [], "referenced_tables": [], "sql": "select 1"},
            permission_owner="owner",
            status=PanelStatus.PUBLISHED,
        )
        BindingMetadataHelper.create_resource_binding(
            resource_id="audit-demo",
            resource_type=ResourceVisibilityType.TOOL,
            scene_id=scene.pk,
        )
        self.create_risk("second", scene_id=scene.pk)
        self.create_risk("third", scene_id=scene.pk)
        field = {
            "field_name": "operator",
            "display_name": "责任人",
            "description": "风险责任人",
            "drill_config": [{"tool": {"uid": "audit-demo", "version": 1}, "config": [], "drill_name": "查台账"}],
        }
        Strategy.objects.filter(pk=self.strategy.pk).update(risk_meta_field_config=[field])
        resource = MCPGetRiskStrategyContexts()
        default = resource.request(risk_ids=["first"], enum_mapping_limit=1)["strategies"][0]
        self.assertEqual(default["risk_meta_field_config"][0]["drill_config"], [])
        self.assertEqual(len(default["event_data_field_configs"]), 1)
        legacy = default["event_data_field_configs"][0]
        self.assertTrue(legacy["is_show"])
        self.assertTrue(legacy["enum_mappings"]["truncated"])
        self.assertEqual(legacy["enum_mappings"]["mappings"], [{"key": "1", "name": "甲"}])
        result = resource.request(
            risk_ids=["first", "second", "third"], include_hidden_fields=True, include_enum_mappings=False
        )
        self.assertEqual(result["returned_count"], 3)
        self.assertEqual(result["risk_strategy_map"]["third"], {"strategy_id": self.strategy.pk, "scene_id": scene.pk})
        without_scene, visible = result["strategies"]
        self.assertEqual(without_scene["event_data_field_configs"][1]["drill_config"], [])
        meta = visible["risk_meta_field_config"][0]
        self.assertEqual(meta["description"], "风险责任人")
        self.assertEqual(
            meta["drill_config"],
            [{**field["drill_config"][0], "tool_name": "示例", "tool_type": "data_search"}],
        )
        hidden = visible["event_data_field_configs"][1]
        self.assertEqual(hidden["drill_config"][0]["tool"]["uid"], "audit-demo")
        self.assertEqual(hidden["drill_config"][0]["tool_name"], "示例")
        self.assertNotIn("is_priority", hidden)
        self.assertNotIn("enum_mappings", visible["event_data_field_configs"][0])
