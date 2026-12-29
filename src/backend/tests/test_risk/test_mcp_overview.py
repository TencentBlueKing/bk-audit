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

from datetime import datetime, timedelta
from unittest import mock

from django.conf import settings
from django.db import connection
from django.db.models import Q
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from services.web.common.scope_permission import ScopePermission
from services.web.risk.models import Risk
from services.web.risk.resources.mcp import MCPGetRiskOverview, MCPListRisks
from services.web.scene.models import Scene
from services.web.strategy_v2.models import Strategy
from tests.base import TestCase


class TestRiskOverview(TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch("services.web.risk.resources.mcp.get_request_username", return_value="tester"))
        self.enterContext(mock.patch.object(Risk, "iam_risk_filter", return_value=Q()))
        self.scene = Scene.objects.create(name="概览场景")
        self.enterContext(mock.patch.object(ScopePermission, "get_scene_ids", return_value=[self.scene.pk]))
        strategy = Strategy.objects.create(namespace=settings.DEFAULT_NAMESPACE, strategy_name="概览策略")
        self.end = timezone.make_aware(datetime(2024, 8, 31, 12))
        self.start = timezone.make_aware(datetime(2024, 2, 29, 12))
        for pk, when in (("before", self.start - timedelta(seconds=1)), ("start", self.start), ("end", self.end)):
            Risk.objects.create(risk_id=pk, raw_event_id=pk, strategy=strategy, scene_id=self.scene.pk, event_time=when)

    def test_default_calendar_window_matches_list(self):
        with mock.patch("services.web.risk.mcp_tools.overview.timezone") as clock:
            clock.localtime.return_value = self.end
            result = MCPGetRiskOverview().request()
            clock.localtime.assert_called_once_with()
        filters = result["applied_filters"]
        self.assertEqual(datetime.fromisoformat(filters["start_time"]), self.start)
        self.assertEqual(datetime.fromisoformat(filters["end_time"]), self.end)
        self.assertEqual(result["summary"]["total_risks"], 1)
        self.assertEqual(result["summary"]["view_counts"]["all"], 1)
        self.assertEqual(MCPListRisks().request(**filters, fields=[])["items"], [{"risk_id": "start"}])

    def test_explicit_boundaries_are_not_extended(self):
        for params, expected in (
            ({"start_time": self.start}, 2),
            ({"end_time": self.start}, 1),
            ({"start_time": self.start, "end_time": self.end}, 1),
        ):
            with self.subTest(params=params):
                result = MCPGetRiskOverview().request(**params, include_view_counts=False)
                self.assertEqual(result["summary"], {"total_risks": expected})
                for name in ("start_time", "end_time"):
                    value = result["applied_filters"][name]
                    self.assertEqual(datetime.fromisoformat(value) if value else None, params.get(name))

    def test_one_primary_key_count_per_requested_view(self):
        for view, include, expected in (("all", False, 1), ("watch", True, 5), ("scene", True, 6)):
            with self.subTest(view=view):
                with CaptureQueriesContext(connection) as queries:
                    result = MCPGetRiskOverview().request(
                        view_type=view, include_view_counts=include, start_time=self.start, top_n=5
                    )
                self.assertNotIn("distributions", result)
                table = connection.ops.quote_name(Risk._meta.db_table)
                sql = [q["sql"] for q in queries if table in q["sql"]]
                self.assertEqual(len(sql), expected, sql)
                for query in sql:
                    self.assertIn("COUNT(", query)
                    self.assertNotIn("GROUP BY", query)
                    self.assertNotIn("has_report", query)
