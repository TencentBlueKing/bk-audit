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

from bk_resource import api, resource
from django.db.models import Q
from django.test import override_settings

from services.web.risk.constants import ItsmVersion, RiskStatus
from services.web.risk.handlers.ticket import ForApprove
from services.web.risk.models import Risk, TicketNode
from services.web.risk.tasks import sync_one_auto_result
from tests.test_risk.test_tickets.base import RuleContext, TicketTest
from tests.test_risk.test_tickets.constants import RISK_INFO


class TestItsmStageDuration(TicketTest):
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)

    def setUp(self):
        iam = patch.object(Risk, "iam_risk_filter", return_value=~Q(pk=None))
        iam.start()
        self.addCleanup(iam.stop)
        self.risk = Risk.objects.create(**{**RISK_INFO, "event_time": self.start})

    def node(self, version, ticket, **fields):
        return TicketNode.objects.create(
            risk_id=self.risk.risk_id,
            operator="admin",
            action="ForApprove",
            timestamp=self.start.timestamp() + 30,
            itsm_version=version,
            process_result={"ticket": ticket, "status": {"current_status": "RUNNING"}},
            **fields,
        )

    def approval(self):
        return resource.risk.get_risk_stage_duration.request(risk_id=self.risk.risk_id)["stages"][0]["external"]

    @patch("services.web.risk.tasks.process_one_risk.delay")
    @patch.object(api.bk_itsm, "ticket_approve_result")
    @patch.object(api.bk_itsm, "get_ticket_info", return_value={"sn": "SN1", "current_status": "FINISHED"})
    def test_v3_terminal_snapshot_without_end_time(self, detail, result, dispatch):
        node = self.node(ItsmVersion.V3, {"sn": "SN1", "id": 42})
        result.return_value = [{"sn": "SN1", "current_status": "FINISHED", "approve_result": False}]
        with patch("django.utils.timezone.now", return_value=self.start + timedelta(seconds=400)):
            sync_one_auto_result(node_id=node.id)

        result.assert_called_once_with(sn=["SN1"])
        external = self.approval()
        self.assertEqual(external["external_id"], "SN1")
        self.assertEqual(external["result"], "rejected")
        self.assertEqual(external["sync_source"], "poll")
        self.assertEqual(external["terminal_reason"], "terminal")
        self.assertEqual(external["local_finished_at"], self.start + timedelta(seconds=400))
        self.assertIsNone(external["external_duration_seconds"])
        self.assertIsNone(external["sync_delay_seconds"])

    @patch("services.web.risk.tasks.process_one_risk.delay")
    @patch.object(api.bk_itsm_v4, "ticket_detail")
    def test_v4_approval_and_sync_delays_are_independent(self, detail, dispatch):
        node = self.node(ItsmVersion.V4, {"id": 42, "sn": "SN1"})
        detail.return_value = {
            "id": 42,
            "status": "finished",
            "approve_result": True,
            "submitted_at": "2025-01-01T08:00:40+08:00",
            "finished_at": "2025-01-01T00:01:40Z",
            "updated_at": "2025-01-01T00:05:00Z",
        }
        for source, seconds in (("callback", 102), ("poll", 400)):
            with patch("django.utils.timezone.now", return_value=self.start + timedelta(seconds=seconds)):
                sync_one_auto_result(node_id=node.id, source=source)
        detail.assert_called_once_with(id="42")
        external = self.approval()
        self.assertEqual(external["external_id"], "42")
        self.assertEqual(external["result"], "approved")
        self.assertEqual(external["sync_source"], "callback")
        self.assertEqual(external["entry_to_start_seconds"], 10)
        self.assertEqual(external["external_duration_seconds"], 60)
        self.assertEqual(external["sync_delay_seconds"], 2)

    @override_settings(BKAPP_ENABLE_ITSM_V4=True)
    @patch.object(api.bk_itsm_v4, "ticket_create", return_value={"id": 42})
    @patch.object(api.bk_itsm_v4, "ticket_detail")
    @patch.object(resource.itsm, "get_service_detail", return_value={"fields": []})
    def test_creation_immediately_completed(self, service, detail, create):
        detail.return_value = {
            "id": 42,
            "status": "finished",
            "approve_result": True,
            "submitted_at": "2025-01-01T00:00:40Z",
            "finished_at": "2025-01-01T00:01:40Z",
        }
        with RuleContext() as (pa, _), patch(
            "django.utils.timezone.now", return_value=self.start + timedelta(seconds=102)
        ):
            ForApprove(risk_id=self.risk.risk_id, operator="admin").run(pa_config={"pa_id": pa.id})
        external = self.approval()
        self.assertEqual(external["sync_source"], "creation")
        self.assertEqual(external["pa_id"], pa.id)
        self.assertEqual(external["external_duration_seconds"], 60)
        self.assertEqual(external["sync_delay_seconds"], 2)
        self.risk.refresh_from_db()
        self.assertEqual(self.risk.status, RiskStatus.AUTO_PROCESS)

    @patch.object(api.bk_itsm, "get_ticket_info")
    @patch.object(api.bk_itsm, "ticket_approve_result")
    def test_v3_active_refresh_uses_detail_for_terminal_time(self, result, detail):
        self.node(ItsmVersion.V3, {"sn": "SN1", "id": 42})
        result.return_value = [{"sn": "SN1", "current_status": "FINISHED", "approve_result": True}]
        detail.return_value = {
            "sn": "SN1",
            "current_status": "FINISHED",
            "create_at": "2025-01-01 08:00:40",
            "end_at": "2025-01-01 08:01:40",
        }
        with patch("django.utils.timezone.now", return_value=self.start + timedelta(seconds=400)):
            ForApprove(risk_id=self.risk.risk_id, operator="admin").run()
        detail.assert_called_once_with(sn="SN1")
        external = self.approval()
        self.assertEqual(external["sync_source"], "active")
        self.assertEqual(external["external_duration_seconds"], 60)
        self.assertEqual(external["sync_delay_seconds"], 300)

    @patch("services.web.risk.tasks.process_one_risk.delay")
    @patch.object(api.bk_itsm_v4, "ticket_detail")
    def test_v4_running_then_failed_without_trusted_end(self, detail, dispatch):
        node = self.node(ItsmVersion.V4, {"id": 42})
        detail.return_value = {"id": 42, "status": "running", "submitted_at": "2025-01-01T00:00:40Z"}
        sync_one_auto_result(node_id=node.id)
        external = self.approval()
        self.assertEqual(external["result"], "running")
        self.assertEqual(external["entry_to_start_seconds"], 10)
        self.assertIsNone(external["local_finished_at"])

        detail.return_value = {"id": 42, "status": "failed", "updated_at": "2025-01-01T00:01:40Z"}
        sync_one_auto_result(node_id=node.id)
        external = self.approval()
        self.assertEqual(external["result"], "failed")
        self.assertEqual(external["terminal_reason"], "terminal")
        self.assertIsNone(external["external_duration_seconds"])
        self.assertIsNone(external["sync_delay_seconds"])

    @patch("services.web.risk.tasks.process_one_risk.delay")
    def test_missing_v3_sn(self, dispatch):
        node = self.node(ItsmVersion.V3, {"id": 42})
        sync_one_auto_result(node_id=node.id)
        external = self.approval()
        self.assertEqual(external["terminal_reason"], "missing_id")
        self.assertIsNone(external["external_id"])
        self.assertIsNone(external["sync_delay_seconds"])
