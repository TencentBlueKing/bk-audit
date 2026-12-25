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


from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import patch

from bk_resource import api, resource
from django.db import connection
from django.db.models import Q

from services.web.risk.constants import ItsmVersion
from services.web.risk.handlers.ticket import ForApprove
from services.web.risk.models import Risk, TicketNode
from services.web.risk.tasks import sync_one_auto_result
from tests.base import FastTransactionTestCase
from tests.test_risk.test_tickets.base import TicketTest
from tests.test_risk.test_tickets.constants import RISK_INFO


class ApprovalFixture:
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


class TestItsmStageDuration(ApprovalFixture, TicketTest):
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
class TestItsmCompletion(ApprovalFixture, FastTransactionTestCase):
    def setUp(self):
        super().setUp()
        self.ticket = self.node(ItsmVersion.V4, {"id": 42, "sn": "SN1"})
        self.terminal = {
            "id": 42,
            "status": "finished",
            "approve_result": True,
            "submitted_at": "2025-01-01T08:00:40+08:00",
            "updated_at": "2025-01-01T00:05:00Z",
            "finished_at": "2025-01-01T00:01:40Z",
        }

    def test_callback_and_poll_compete_for_same_node(self, detail, dispatch):
        callback_locked = Event()
        poll_started = Event()

        def fetch_detail(**kwargs):
            callback_locked.set()
            if not poll_started.wait(5):
                raise TimeoutError("轮询未进入数据库查询")
            return self.terminal

        def observe_poll(execute, sql, params, many, context):
            if "FOR UPDATE" in sql:
                poll_started.set()
            return execute(sql, params, many, context)

        def poll():
            self.assertTrue(callback_locked.wait(5))
            try:
                with connection.execute_wrapper(observe_poll):
                    sync_one_auto_result(node_id=self.ticket.id, source="poll")
            finally:
                connection.close()

        detail.side_effect = fetch_detail
        completed = self.start + timedelta(seconds=102)
        with patch("django.utils.timezone.now", return_value=completed), ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(poll)
            sync_one_auto_result(node_id=self.ticket.id, source="callback")
            pending.result(timeout=5)

        self.assertTrue(poll_started.is_set())
        detail.assert_called_once_with(id="42")
        dispatch.assert_called_once_with(risk_id=self.risk.risk_id, trigger_node_id=str(self.ticket.id))
        external = self.approval()
        self.assertEqual(external["sync_source"], "callback")
        self.assertEqual(external["result"], "approved")
        self.assertEqual(external["local_finished_at"], completed)
        self.assertEqual(external["external_duration_seconds"], 60)
        self.assertEqual(external["sync_delay_seconds"], 2)
