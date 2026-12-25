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

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from bk_resource import resource
from django.db import transaction
from django.db.models import Q
from django.test import override_settings

from services.web.risk.constants import RiskStatus
from services.web.risk.handlers.ticket import (
    AutoProcess,
    CloseRisk,
    CustomProcess,
    ForApprove,
    NewRisk,
    ReOpen,
    RiskExperienceRecord,
    TransOperator,
    api,
)
from services.web.risk.models import Risk, TicketNode
from tests.test_risk.test_tickets.base import RiskContext, RuleContext, TicketTest
from tests.test_risk.test_tickets.constants import (
    APPROVE_SERVICE_INFO,
    CUSTOM_AUTO_PROCESS_PARAMS,
    SOPS_TEMPLATE_INFO,
)


@override_settings(BKAPP_ENABLE_ITSM_V4=True)
class TestStageTransitions(TicketTest):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def setUp(self):
        iam = patch.object(Risk, "iam_risk_filter", return_value=~Q(pk=None))
        iam.start()
        self.addCleanup(iam.stop)
        self.risk = self.enterContext(RiskContext({"event_time": self.start}))
        self.pa, _ = self.enterContext(RuleContext())
        self.config = {**CUSTOM_AUTO_PROCESS_PARAMS, "pa_id": self.pa.id}

    def at(self, seconds):
        return self.start + timedelta(seconds=seconds)

    def run_flow(self, handler, seconds, **kwargs):
        at = self.at(seconds)

        class FixedTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return at

        with patch("services.web.risk.handlers.ticket.datetime") as clock:
            clock.datetime = FixedTime
            handler(risk_id=self.risk.risk_id, operator="admin").run(**kwargs)

    def timeline(self, seconds):
        return resource.risk.get_risk_stage_duration.request(risk_id=self.risk.risk_id, as_of=self.at(seconds))

    @patch.object(api.bk_itsm_v4, "workflows", return_value=APPROVE_SERVICE_INFO)
    @patch.object(api.bk_itsm_v4, "ticket_create", side_effect=[{"id": "1"}, {"id": "2"}])
    @patch.object(api.bk_itsm_v4, "ticket_detail")
    def test_rejection_then_approval(self, detail, *_):
        detail.side_effect = [
            {"id": "1", "status": "running"},
            {"id": "1", "status": "finished", "approve_result": False},
            {"id": "2", "status": "running"},
            {"id": "2", "status": "finished", "approve_result": True},
        ]
        self.run_flow(NewRisk, 10)
        self.run_flow(ForApprove, 20)
        self.run_flow(ForApprove, 35)
        self.run_flow(CustomProcess, 39, custom_action=AutoProcess.__name__, **self.config)
        self.run_flow(ForApprove, 40, pa_config=self.config)
        self.run_flow(ForApprove, 55)

        result = self.timeline(60)
        stages = result["stages"]
        self.assertEqual(
            [(s["stage"], s["duration_seconds"]) for s in stages],
            [("new", 10), ("for_approve", 15), ("await_deal", 5), ("for_approve", 15), ("dispatch_pending", None)],
        )
        self.assertEqual(stages[-1]["elapsed_seconds"], 5)
        self.assertEqual(
            [t for t in result["transitions"] if t["from_status"] == RiskStatus.FOR_APPROVE],
            [
                {
                    "node_id": stages[1]["node_id"],
                    "timestamp": self.at(35),
                    "from_status": "for_approve",
                    "to_status": "await_deal",
                },
                {
                    "node_id": stages[3]["node_id"],
                    "timestamp": self.at(55),
                    "from_status": "for_approve",
                    "to_status": "auto_process",
                },
            ],
        )
        self.assertEqual(self.timeline(30)["stages"][-1]["elapsed_seconds"], 10)

    @patch.object(api.bk_itsm_v4, "workflows", return_value=APPROVE_SERVICE_INFO)
    @patch.object(api.bk_itsm_v4, "ticket_create", return_value={"id": "1"})
    @patch.object(api.bk_itsm_v4, "ticket_detail")
    def test_rollback_and_retry_approval(self, detail, *_):
        detail.return_value = {"id": "1", "status": "running"}
        self.run_flow(NewRisk, 10)
        self.run_flow(ForApprove, 20)
        detail.return_value = {"id": "1", "status": "finished", "approve_result": True}
        with self.assertRaises(RuntimeError), transaction.atomic():
            self.run_flow(ForApprove, 25)
            raise RuntimeError()
        self.assertEqual(self.timeline(30)["stages"][-1]["elapsed_seconds"], 10)
        self.run_flow(ForApprove, 35)
        result = self.timeline(40)
        self.assertEqual(result["stages"][-1]["elapsed_seconds"], 5)
        self.assertEqual([t["timestamp"] for t in result["transitions"]], [self.at(10), self.at(35)])

    def test_unknown_historical_dispatch(self):
        for action, seconds in [("NewRisk", 10), ("ForApprove", 20), ("AutoProcess", 40)]:
            TicketNode.objects.create(
                risk_id=self.risk.risk_id, action=action, operator="admin", timestamp=self.at(seconds).timestamp()
            )

        stages = self.timeline(50)["stages"]
        self.assertEqual([s["stage"] for s in stages], ["new", "for_approve", "dispatch_pending", "auto_process"])
        self.assertEqual(stages[2]["reason"], "missing_transition")
        self.assertIsNone(stages[2]["entered_at"])
        self.assertIsNone(stages[2]["duration_seconds"])
        self.assertEqual(stages[2]["exited_at"], self.at(40))
        self.assertEqual(stages[3]["elapsed_seconds"], 10)

    @patch.object(api.bk_sops, "get_template_info", return_value=SOPS_TEMPLATE_INFO)
    @patch.object(api.bk_sops, "start_task", return_value=None)
    @patch.object(api.bk_sops, "create_task", side_effect=[{"task_id": 1}, {"task_id": 2}])
    @patch.object(api.bk_sops, "get_task_status")
    def test_direct_execution_and_new_task_after_refresh(self, status, *_):
        self.pa.need_approve = False
        self.pa.save(update_fields=["need_approve"])
        status.side_effect = [{"state": state} for state in ("RUNNING", "RUNNING", "FINISHED", "RUNNING")]
        self.run_flow(NewRisk, 10)
        self.run_flow(AutoProcess, 30)
        self.run_flow(AutoProcess, 35)
        self.run_flow(AutoProcess, 40)
        self.run_flow(TransOperator, 45, new_operators=["admin"])
        self.run_flow(RiskExperienceRecord, 50)
        self.run_flow(AutoProcess, 60, pa_config=self.config)

        result = self.timeline(70)
        self.assertEqual(
            [e["action"] for e in result["events"]],
            ["NewRisk", "AutoProcess", "TransOperator", "RiskExperienceRecord", "AutoProcess"],
        )
        self.assertEqual(
            [(s["stage"], s["duration_seconds"]) for s in result["stages"]],
            [("new", 0), ("dispatch_pending", 20), ("auto_process", 10), ("await_deal", 20), ("auto_process", None)],
        )
        self.assertEqual(result["stages"][-1]["elapsed_seconds"], 10)
        self.assertNotEqual(result["stages"][2]["node_id"], result["stages"][-1]["node_id"])
        self.assertEqual(result["stages"][2]["attempt"], 1)

    @patch.object(api.bk_sops, "get_node_data", return_value={"inputs": {}})
    @patch.object(api.bk_sops, "operate_node", return_value=None)
    @patch("services.web.risk.resources.risk.sync_auto_result.apply_async")
    @patch.object(api.bk_sops, "get_task_status")
    def test_retry_preserves_previous_execution(self, status, *_):
        node = TicketNode.objects.create(
            risk_id=self.risk.risk_id,
            operator="admin",
            action="AutoProcess",
            timestamp=self.at(10).timestamp(),
            process_result={"task": {"task_id": 1}},
        )
        status.side_effect = [
            {"state": "FAILED", "children": {"one": {"id": "one", "state": "FAILED"}}},
            {"state": "RUNNING"},
        ]
        with patch("services.web.risk.resources.risk.time.time", return_value=self.at(30).timestamp()):
            resource.risk.retry_auto_process.request(risk_id=self.risk.risk_id, node_id=node.id)
        stages = self.timeline(40)["stages"]
        self.assertEqual([(s["node_id"], s["attempt"]) for s in stages], [(node.id, 1), (node.id, 2)])
        self.assertEqual(stages[0]["duration_seconds"], 20)
        self.assertEqual(stages[1]["elapsed_seconds"], 10)
        self.assertEqual(len(self.timeline(20)["stages"]), 1)

    def test_reopen_starts_fresh_round_after_close(self):
        self.run_flow(NewRisk, 10)
        self.run_flow(CloseRisk, 30, description="first")
        self.run_flow(ReOpen, 100, new_operators=["admin"])
        self.run_flow(TransOperator, 110, new_operators=["admin"])
        self.run_flow(RiskExperienceRecord, 115)
        self.run_flow(CloseRisk, 150, description="second")

        result = self.timeline(130)
        self.assertEqual(result["creation_delay_seconds"], 10)
        self.assertIsNone(result["closed_at"])
        self.assertEqual(result["stages"][-1]["elapsed_seconds"], 30)
        self.assertEqual([s["round"] for s in result["stages"]], [1, 2])
        self.assertEqual([e["round"] for e in result["events"]], [1, 1, 2, 2, 2])
        self.assertEqual(self.timeline(60)["closed_at"], self.at(30))

        result = self.timeline(160)
        self.assertEqual([r["total_seconds"] for r in result["rounds"]], [20, 50])
        self.assertEqual([r["closed_at"] for r in result["rounds"]], [self.at(30), self.at(150)])
        self.assertEqual(result["total_seconds"], 70)
        self.assertEqual(result["close_gap_seconds"], 0)

    def test_duplicate_task_refresh_and_late_external_completion(self):
        self.run_flow(NewRisk, 10)
        for seconds, task_id, state in [(20, 1, "RUNNING"), (30, 1, "RUNNING"), (40, 2, "FINISHED")]:
            TicketNode.objects.create(
                risk_id=self.risk.risk_id,
                action="AutoProcess",
                operator="admin",
                timestamp=self.at(seconds).timestamp(),
                process_result={"task": {"task_id": task_id}, "status": {"state": state}},
            )
        TicketNode.objects.create(
            risk_id=self.risk.risk_id, action="CloseRisk", operator="admin", timestamp=self.at(50).timestamp()
        )
        result = self.timeline(70)
        self.assertEqual(
            [e["action"] for e in result["events"]],
            ["NewRisk", "AutoProcess", "AutoProcess", "AutoProcess", "CloseRisk"],
        )
        executions = [s for s in result["stages"] if s["stage"] == "auto_process"]
        self.assertEqual([s["duration_seconds"] for s in executions], [20, 10])
        self.assertEqual(executions[-1]["exited_at"], self.at(50))
        self.assertIsNone(executions[-1]["elapsed_seconds"])

    @patch.object(api.bk_itsm_v4, "workflows", return_value=APPROVE_SERVICE_INFO)
    @patch.object(api.bk_itsm_v4, "ticket_create", return_value={"id": "1"})
    @patch.object(api.bk_itsm_v4, "ticket_detail")
    def test_approval_refresh_visible_without_splitting_stage(self, detail, *_):
        detail.side_effect = [
            {"id": "1", "status": "running"},
            {"id": "1", "status": "suspend"},
            {"id": "1", "status": "suspend"},
        ]
        self.run_flow(NewRisk, 10)
        self.run_flow(ForApprove, 20)
        self.run_flow(ForApprove, 30)
        self.run_flow(ForApprove, 35)
        result = self.timeline(40)
        self.assertEqual(len(result["stages"]), 2)
        self.assertEqual(result["stages"][1]["elapsed_seconds"], 20)
        self.assertEqual([t["timestamp"] for t in result["transitions"]], [self.at(10), self.at(30)])
        self.assertEqual(result["transitions"][-1]["external_status"], "SUSPEND")
