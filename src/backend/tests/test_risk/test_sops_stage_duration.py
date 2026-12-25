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
from django.core.management import call_command
from django.db.models import Q

from services.web.risk.constants import RiskStatus, TicketNodeStatus
from services.web.risk.handlers.ticket import AutoProcess, CloseRisk
from services.web.risk.models import ProcessApplication, Risk, TicketNode
from services.web.risk.tasks import sync_auto_result, sync_one_auto_result
from tests.base import TestCase
from tests.test_risk.test_tickets.base import RiskContext, RuleContext
from tests.test_risk.test_tickets.constants import (
    RISK_INFO,
    SOPS_FLOW_INFO,
    SOPS_TEMPLATE_INFO,
)


class TestSopsStageDuration(TestCase):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    status = {
        "state": "FINISHED",
        "start_time": "2025-01-01T08:00:40+08:00",
        "finish_time": "2025-01-01T08:01:40+08:00",
    }

    def setUp(self):
        self.enterContext(patch.object(Risk, "iam_risk_filter", return_value=~Q(pk=None)))
        self.risk = Risk.objects.create(**{**RISK_INFO, "event_time": self.start})
        self.node = self.add_node("AutoProcess", 30, pa_id=7, process_result={"task": {"task_id": 123}, "pa_id": 7})

    def at(self, seconds):
        return self.start + timedelta(seconds=seconds)

    def add_node(self, action, seconds, **fields):
        return TicketNode.objects.create(
            risk_id=self.risk.risk_id,
            operator="admin",
            action=action,
            timestamp=self.at(seconds).timestamp(),
            **fields,
        )

    def timeline(self, **kwargs):
        return resource.risk.get_risk_stage_duration.request(risk_id=self.risk.risk_id, **kwargs)

    def sync(self, seconds, status, **kwargs):
        with (
            patch("django.utils.timezone.now", return_value=self.at(seconds)),
            patch("services.web.risk.tasks.api.bk_sops.get_task_status", return_value=status),
            patch("services.web.risk.tasks.process_one_risk.delay"),
        ):
            sync_one_auto_result(node_id=self.node.id, **kwargs)

    def test_poll_timing(self):
        self.add_node("CloseRisk", 410)
        self.sync(400, self.status)
        stage = self.timeline()["stages"][0]
        self.assertEqual(stage["duration_seconds"], 380)
        self.assertEqual(
            stage["external"],
            {
                "external_id": "123",
                "pa_id": 7,
                "result": "FINISHED",
                "external_started_at": self.at(40),
                "external_finished_at": self.at(100),
                "local_finished_at": self.at(400),
                "sync_source": "poll",
                "terminal_reason": "terminal",
                "external_duration_reason": None,
                "external_duration_seconds": 60,
                "sync_delay_reason": None,
                "sync_delay_seconds": 300,
            },
        )

    def test_history_uses_only_snapshot_and_never_fallback_start(self):
        self.node.sops_start_time = self.node.timestamp
        self.node.status = "finished"
        self.node.process_result["status"] = {"state": "FINISHED", "finish_time": self.status["finish_time"]}
        self.node.save()
        with patch("services.web.risk.tasks.api.bk_sops.get_task_status") as fetch:
            timing = self.timeline()["stages"][0]["external"]
        fetch.assert_not_called()
        self.assertEqual(timing["sync_source"], "unknown")
        self.assertEqual(timing["external_finished_at"], self.at(100))
        for key in ("external_started_at", "external_duration_seconds", "sync_delay_seconds"):
            self.assertIsNone(timing[key])
        self.node.process_result["status"] = self.status
        self.node.save()
        timing = self.timeline()["stages"][0]["external"]
        self.assertEqual(timing["external_duration_seconds"], 60)
        self.assertIsNone(timing["local_finished_at"])
        before = self.timeline(as_of=self.at(90))["stages"][0]["external"]
        self.assertIsNone(before["result"])
        self.assertIsNone(before["terminal_reason"])
        self.node.process_result["status"] = {"state": "FINISHED"}
        self.node.save()
        unknown = self.timeline()["stages"][0]["external"]
        self.assertIsNone(unknown["result"])
        self.assertIsNone(unknown["terminal_reason"])

    def test_creation_and_active_refresh(self):
        with RuleContext(pa_info={"need_approve": False}) as (_, rule):
            for initial, source in ((self.status, "creation"), ({"state": "RUNNING"}, "active")):
                with (
                    RiskContext(
                        {"rule_id": rule.rule_id, "rule_version": rule.version, "status": RiskStatus.AUTO_PROCESS}
                    ) as risk,
                    patch("django.utils.timezone.now", return_value=self.at(102)),
                    patch(
                        "services.web.risk.handlers.ticket.api.bk_sops.get_template_info",
                        return_value=SOPS_TEMPLATE_INFO,
                    ),
                    patch("services.web.risk.handlers.ticket.api.bk_sops.create_task", return_value=SOPS_FLOW_INFO),
                    patch("services.web.risk.handlers.ticket.api.bk_sops.start_task"),
                    patch(
                        "services.web.risk.handlers.ticket.api.bk_sops.get_task_status",
                        side_effect=[initial, self.status],
                    ),
                    patch("services.web.risk.handlers.ticket.RiskFlowBaseHandler.auth_current_operator"),
                    patch("services.web.risk.handlers.ticket.RiskFlowBaseHandler.notice_current_operator"),
                ):
                    AutoProcess(risk_id=risk.risk_id, operator="admin").run()
                    if source == "active":
                        AutoProcess(risk_id=risk.risk_id, operator="admin").run()
                    result = resource.risk.get_risk_stage_duration.request(risk_id=risk.risk_id)
                    timing = result["stages"][0]["external"]
                    self.assertEqual(timing["sync_source"], source)
                    self.assertEqual(timing["sync_delay_seconds"], 2)

    def retry_failed_task(self):
        failed = {**self.status, "state": "FAILED", "children": {"one": {"id": "one", "state": "FAILED"}}}
        self.sync(102, failed, source="callback")
        with (
            patch(
                "services.web.risk.resources.risk.api.bk_sops.get_task_status",
                side_effect=[failed, {"state": "RUNNING"}],
            ),
            patch("services.web.risk.resources.risk.api.bk_sops.get_node_data", return_value={"inputs": {}}),
            patch("services.web.risk.resources.risk.api.bk_sops.operate_node"),
            patch("services.web.risk.resources.risk.sync_auto_result.apply_async"),
            patch("services.web.risk.resources.risk.time.time", return_value=self.at(120).timestamp()),
        ):
            resource.risk.retry_auto_process.request(risk_id=self.risk.risk_id, node_id=self.node.id)

    def test_retry_keeps_previous_completion(self):
        self.retry_failed_task()
        self.node.refresh_from_db()
        self.assertEqual(self.node.sops_start_time, self.at(40).timestamp())
        ProcessApplication.objects.create(id=7, name="测试套餐", sops_template_id=1)
        with patch("django.utils.timezone.now", return_value=self.at(130)):
            records = resource.risk.list_pa_execution_records.request(pa_id=7)["results"]
        self.assertEqual([row["id"] for row in records], [self.node.id])
        self.sync(130, {**self.status, "state": "RUNNING"})
        retry = self.timeline(as_of=self.at(130))["stages"][-1]["external"]
        self.assertIsNone(retry["external_started_at"])
        self.sync(
            400,
            {
                **self.status,
                "finish_time": self.at(200).isoformat(),
                "children": {"one": {"id": "one", "state": "FINISHED", "start_time": self.at(140).isoformat()}},
            },
        )
        self.add_node("CloseRisk", 410)
        before_retry = self.timeline(as_of=self.at(110))["stages"][0]["external"]
        self.assertEqual((before_retry["result"], before_retry["sync_source"]), ("FAILED", "callback"))
        first, second = [stage["external"] for stage in self.timeline()["stages"]]
        self.assertEqual(
            (first["result"], first["sync_source"], first["sync_delay_seconds"]), ("FAILED", "callback", 2)
        )
        self.node.refresh_from_db()
        self.assertEqual(self.node.duration, 60)
        self.assertEqual(self.node.external_started_at, self.at(140))
        self.assertEqual(second["external_duration_seconds"], 60)
        record = resource.risk.get_pa_execution_record_detail.request(id=self.node.id)
        self.assertEqual(record["duration"], 60)
        self.assertEqual(record["start_time"], "2025-01-01 08:02:20")
        self.assertEqual(
            (second["result"], second["sync_source"], second["sync_delay_seconds"]), ("FINISHED", "poll", 200)
        )

    def test_retry_old_task_keeps_approval_and_ignores_previous_start(self):
        self.add_node("ForApprove", 110)
        self.risk.status = RiskStatus.FOR_APPROVE
        self.risk.save(update_fields=["status"])
        self.retry_failed_task()
        result = self.timeline(as_of=self.at(130))
        stages = result["stages"]
        self.assertEqual([s["stage"] for s in stages], ["auto_process", "for_approve"])
        self.assertEqual(stages[-1]["elapsed_seconds"], 20)
        self.assertEqual(stages[0]["external"]["result"], "FAILED")
        self.sync(400, {**self.status, "finish_time": self.at(200).isoformat()})
        self.node.refresh_from_db()
        self.assertIsNone(self.node.duration)
        self.assertIsNone(self.node.process_result["duration"])
        self.assertEqual(self.node.sops_start_time, self.at(40).timestamp())
        record = resource.risk.get_pa_execution_record_detail.request(id=self.node.id)
        self.assertIsNone(record["duration"])
        records = resource.risk.list_pa_execution_records.request(risk_id=self.risk.pk)["results"]
        self.assertIsNone(records[0]["duration"])

    @patch("services.web.risk.tasks.process_one_risk.delay")
    @patch("services.web.risk.resources.risk.api.bk_sops.operate_task")
    @patch("services.web.risk.resources.risk.api.bk_sops.get_task_status")
    def test_revoke_records_first_source(self, status, *_):
        status.side_effect = [{"state": "RUNNING"}, {**self.status, "state": "REVOKED"}]
        resource.risk.force_revoke_auto_process.request(risk_id=self.risk.pk, node_id=self.node.id, source="close")
        self.assertEqual(self.timeline()["stages"][0]["external"]["sync_source"], "revoke")

    def test_close_revoke_reports_independent_audit(self):
        with (
            patch("bk_audit.contrib.bk_audit.client.bk_audit_client.add_event") as audit,
            patch(
                "services.web.risk.resources.risk.api.bk_sops.get_task_status",
                side_effect=[{"state": "RUNNING"}, {**self.status, "state": "REVOKED"}],
            ),
            patch("services.web.risk.resources.risk.api.bk_sops.operate_task"),
            patch("services.web.risk.tasks.process_one_risk.delay"),
        ):
            CloseRisk(risk_id=self.risk.risk_id, operator="admin").process(description="close")
        events = [
            call.kwargs
            for call in audit.call_args_list
            if (call.kwargs["extend_data"].get("request_data") or {}).get("node_id") == self.node.id
        ]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["instance"].instance_id, self.risk.risk_id)
        self.assertEqual(self.timeline()["stages"][0]["external"]["sync_source"], "close")

    def test_close_query_failure_keeps_running(self):
        with (
            patch("django.utils.timezone.now", return_value=self.at(410)),
            patch("services.web.risk.resources.risk.api.bk_sops.get_task_status", side_effect=TimeoutError),
            patch("services.web.risk.tasks.process_one_risk.delay"),
        ):
            CloseRisk(risk_id=self.risk.risk_id, operator="admin").process(description="close")
        timing = self.timeline()["stages"][0]["external"]
        self.node.refresh_from_db()
        self.assertEqual(self.node.status, TicketNodeStatus.RUNNING)
        self.assertEqual(self.node.process_result["close_query_failure"]["reason"], "query_failed")
        self.assertIsNone(timing["terminal_reason"])
        self.assertIsNone(timing["local_finished_at"])
        self.assertIsNone(timing["external_duration_seconds"])
        self.assertIsNone(timing["sync_delay_seconds"])

        with patch("services.web.risk.tasks.sync_one_auto_result.apply_async") as dispatch:
            sync_auto_result()
            self.assertEqual(dispatch.call_args.kwargs["kwargs"], {"node_id": self.node.id, "source": "poll"})
            self.sync(450, self.status)
            sync_auto_result()
            dispatch.assert_called_once()
        self.node.refresh_from_db()
        self.assertEqual(self.node.process_result["status"]["state"], "FINISHED")
        self.assertEqual(self.node.local_finished_at, self.at(450))
        self.assertEqual(self.node.terminal_reason, "terminal")
        self.assertEqual(self.node.process_result["close_query_failure"]["reason"], "query_failed")

    def test_governance_forced_completion(self):
        self.risk.status = RiskStatus.CLOSED
        self.risk.save(update_fields=["status"])
        with patch("django.utils.timezone.now", return_value=self.at(420)):
            call_command("govern_running_ticketnode", "--apply", "--skip-stats")
        timing = self.timeline()["stages"][0]["external"]
        self.assertEqual(timing["terminal_reason"], "forced")
        self.assertEqual(timing["local_finished_at"], self.at(420))
        self.assertIsNone(timing["external_duration_seconds"])
        self.assertIsNone(timing["sync_delay_seconds"])
