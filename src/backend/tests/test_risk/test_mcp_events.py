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

import json
import re
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.db import connection
from django.db.models import Q
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import resolve
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from apps.permission.handlers.actions import ActionEnum
from core.utils.time import mstimestamp_to_date_string
from services.web.risk.constants import RiskStatus
from services.web.risk.mcp_tools.exceptions import (
    InvalidRiskQuery,
    RiskNotAccessible,
    RiskQueryFailed,
    RiskQueryTimeout,
    RiskResponseTooLarge,
)
from services.web.risk.models import Risk, TicketPermission, UserType
from services.web.risk.resources.mcp import MCPListRiskEvents
from services.web.strategy_v2.models import Strategy
from tests.base import TestCase


def millis(value):
    return int(value.timestamp() * 1000)


def bucket(*hits, total=None):
    return hits, len(hits) if total is None else total


def response(**buckets):
    rows, counts = [], []
    for key, (hits, total) in buckets.items():
        rows.extend({"risk_bucket": int(key), **hit} for hit in hits)
        counts.append({"risk_bucket": int(key), "count": total})
    return [{"list": rows}, {"list": counts}]


class TestMCPRiskEvents(TestCase):
    """仅替换 IAM 策略和 Doris 边界，使用真实本地授权、事件解析与序列化链路。"""

    def setUp(self):
        super().setUp()
        self.now = timezone.now().replace(microsecond=0)
        self.iam = self.create_risk("iam", 3)
        self.local = self.create_risk("local", 1)
        self.create_risk("blocked", 2)
        for risk_id, user in (("local", "reader"), ("blocked", "other")):
            TicketPermission.objects.create(
                risk_id=risk_id, user=user, action=ActionEnum.LIST_RISK.id, user_type=UserType.CONFIRMER
            )
        self.enterContext(patch("services.web.risk.resources.mcp.get_request_username", return_value="reader"))
        self.iam_filter = self.enterContext(patch.object(Risk, "iam_risk_filter", return_value=Q(risk_id="iam")))
        self.target = self.enterContext(
            patch(
                "services.web.risk.handlers.event_query.RiskEventDorisQueryService._get_event_table",
                return_value="123_event",
            )
        )
        self.query = self.enterContext(patch("services.web.bkbase.query.query_sync_bulk"))
        self.tool = MCPListRiskEvents()

    def create_risk(self, key, days):
        fields = [{"field_name": "legacy"}, {"field_name": "hidden", "is_show": False}]
        strategy = Strategy.objects.create(
            namespace=self.namespace,
            strategy_name=key,
            event_data_field_configs=fields,
            event_evidence_field_configs=fields,
        )
        start = self.now - timedelta(days=days)
        return Risk.objects.create(
            risk_id=key,
            strategy=strategy,
            raw_event_id=f"raw-{key}",
            event_time=start,
            event_end_time=start + timedelta(seconds=5, microseconds=123000),
        )

    def hit(self, risk, event_id, **extra):
        timestamp = millis(risk.event_time)
        return {
            "strategy_id": risk.strategy_id,
            "raw_event_id": risk.raw_event_id,
            "event_id": event_id,
            "event_time": 1,
            "dtEventTimeStamp": timestamp,
            "event_content": "发现异常",
            "event_data": {"legacy": "甲乙丙", "hidden": "隐藏"},
            "event_evidence": {"legacy": "一二三", "hidden": "隐藏"},
            "system_id": "test",
            "resource_type_id": "test",
            "action_id": "test",
            "cloudId": 1,
            "path": "/internal",
            "bk_data_id": 123,
            "serverIp": "private",
            "ext": {"id": "private"},
            **extra,
        }

    def batch_sql(self):
        self.query.assert_called_once()
        args, kwargs = self.query.call_args
        self.assertEqual(kwargs["scene"], "risk_event_mcp_batch")
        requests = args[0]
        self.assertEqual(len(requests), 2)
        statements = []
        for request in requests:
            self.assertEqual(request["prefer_storage"], "doris")
            sql = re.sub(r'[`"\s]', "", request["sql"].lower())
            self.assertIn("123_event", sql)
            statements.append(sql.split("unionall"))
        return statements

    def post(self, body):
        path = "/api/v1/mcp_user/risks/events/"
        request = APIRequestFactory().post(path, body, format="json")
        force_authenticate(request, user=SimpleNamespace(username="reader", is_authenticated=True))
        with patch("core.permissions.get_app_info"):
            return resolve(path).func(request)

    def test_no_visibility_never_contacts_doris(self):
        for key in ("blocked", "missing"):
            with self.subTest(key=key), self.assertRaises(RiskNotAccessible) as error:
                self.tool.request(risk_ids=[key])
            self.assertEqual(error.exception.STATUS_CODE, 404)
            self.assertEqual(str(error.exception.code), "2928002")
            rejected = self.post({"risk_ids": [key]})
            self.assertEqual(rejected.status_code, 404)
            self.assertEqual(str(rejected.data["code"]), "2928002")
        result = self.post({"risk_ids": ["blocked", "missing"]})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(
            result.data,
            {
                "results": [],
                "missing_or_unauthorized_risk_ids": ["blocked", "missing"],
                "requested_count": 2,
                "returned_count": 0,
            },
        )
        self.target.assert_not_called()
        self.query.assert_not_called()

    def test_mixed_access_merged_filters_and_projection(self):
        self.query.return_value = response(
            **{
                "0": bucket(self.hit(self.local, "a"), total=3),
                "1": bucket(self.hit(self.iam, "b"), total=7),
            }
        )
        with CaptureQueriesContext(connection) as queries:
            data = self.tool.request(
                risk_ids=["local", "blocked", "iam", "missing", "local"],
                page_size=5,
                per_risk_limit=1,
                max_field_length=2,
            )
        quote = connection.ops.quote_name
        for field in ("event_content", "event_data", "event_evidence"):
            column = f"{quote(Risk._meta.db_table)}.{quote(field)}"
            self.assertFalse(any(column in query["sql"] for query in queries), field)
        self.iam_filter.assert_called_once_with(ActionEnum.LIST_RISK, username="reader")
        self.assertEqual(data["requested_count"], 4)
        self.assertEqual(data["returned_count"], 2)
        self.assertEqual(data["missing_or_unauthorized_risk_ids"], ["blocked", "missing"])
        data_sql, count_sql = self.batch_sql()
        for parts in (data_sql, count_sql):
            self.assertEqual(len(parts), 2)
            for i, risk in enumerate((self.local, self.iam)):
                sql = parts[i]
                self.assertIn(f"{i}asrisk_bucket", sql)
                self.assertIn("thedate", sql)
                self.assertIn(f"strategy_id={risk.strategy_id}", sql)
                self.assertIn(f"raw_event_id='{risk.raw_event_id}'", sql)
                self.assertIn(f"dteventtimestamp>={millis(risk.event_time)}", sql)
                self.assertIn(f"dteventtimestamp<{millis(risk.event_end_time) + 1}", sql)
                self.assertNotIn("raw-blocked", sql)
        for i, risk in enumerate((self.local, self.iam)):
            self.assertIn("limit1", data_sql[i])
            self.assertIn("count(*)", count_sql[i])
            timestamp = millis(risk.event_time)
            item = data["results"][i]
            self.assertEqual(item["risk_id"], risk.risk_id)
            self.assertEqual(item["total"], (3, 7)[i])
            self.assertEqual(item["num_pages"], item["total"])
            self.assertEqual(len(item["events"]), 1)
            event = item["events"][0]
            self.assertEqual(event["event_id"], ("a", "b")[i])
            self.assertEqual(event["event_time"], mstimestamp_to_date_string(timestamp))
            self.assertEqual(event["event_content"], "发现")
            self.assertEqual(event["event_data"], {"legacy": "甲乙"})
            self.assertEqual(event["event_evidence"], {"legacy": "一二"})
            self.assertCountEqual(
                event["truncated_fields"], ["event_data.legacy", "event_evidence.legacy", "event_content"]
            )
            self.assertFalse(
                set(event)
                & {
                    "system_id",
                    "resource_type_id",
                    "action_id",
                    "dtEventTimeStamp",
                    "cloudId",
                    "path",
                    "bk_data_id",
                    "serverIp",
                    "ext",
                }
            )

    def test_custom_projection_and_all_unlimited(self):
        self.query.return_value = response(
            **{"0": bucket(self.hit(self.iam, "a", event_data={"legacy": "甲乙丙", "other": "其他", "hidden": "隐藏"}))}
        )
        result = self.tool.request(risk_ids=["iam"], event_data_mode="custom", event_data_fields=["other"])
        self.assertEqual(result["results"][0]["events"][0]["event_data"], {"other": "其他"})
        event = self.tool.request(risk_ids=["iam"], event_data_mode="all", max_field_length=0)["results"][0]["events"][
            0
        ]
        self.assertEqual(event["event_data"], {"legacy": "甲乙丙", "other": "其他", "hidden": "隐藏"})
        self.assertEqual(event["truncated_fields"], [])

    def test_json_and_array_evidence_respect_field_visibility(self):
        evidence = [{"visible": "abcdef", "hidden": "private"}]
        for source in (evidence, json.dumps(evidence)):
            with self.subTest(source=source):
                self.query.return_value = response(**{"0": bucket(self.hit(self.iam, "a", event_evidence=source))})
                data = self.tool.request(risk_ids=["iam"], max_field_length=3)
                event = data["results"][0]["events"][0]
                self.assertEqual(event["event_evidence"], [{"visible": "abc"}])
                self.assertIn("event_evidence[0].visible", event["truncated_fields"])

    def test_user_window_cannot_extend_risk_window(self):
        self.query.return_value = response(**{"0": bucket()})
        self.tool.request(
            risk_ids=["iam"],
            start_time=(self.iam.event_time - timedelta(days=1)).isoformat(),
            end_time=self.now.isoformat(),
        )
        for (sql,) in self.batch_sql():
            self.assertIn(f"dteventtimestamp>={millis(self.iam.event_time)}", sql)
            self.assertIn(f"dteventtimestamp<{millis(self.iam.event_end_time) + 1}", sql)

    def test_disjoint_window_skips_query(self):
        data = self.tool.request(
            risk_ids=["iam"], start_time=(self.now - timedelta(hours=1)).isoformat(), end_time=self.now.isoformat()
        )
        self.assertEqual(data["results"][0]["events"], [])
        self.assertEqual(data["results"][0]["total"], 0)
        self.query.assert_not_called()

    def test_cross_bucket_mismatch_fails_closed(self):
        for extra in (
            {"strategy_id": self.local.strategy_id},
            {"raw_event_id": self.local.raw_event_id},
            {"dtEventTimeStamp": millis(self.iam.event_end_time) + 1},
        ):
            self.query.return_value = response(**{"0": bucket(self.hit(self.iam, "a", **extra))})
            with self.subTest(extra=extra), self.assertRaises(RiskQueryFailed):
                self.tool.request(risk_ids=["iam"])

    def test_request_end_precision_intersects_single_event_window(self):
        at = self.iam.event_time.replace(microsecond=616000)
        Risk.objects.filter(pk=self.iam.pk).update(event_time=at, event_end_time=at)
        self.iam.refresh_from_db()
        self.query.return_value = response(**{"0": bucket(self.hit(self.iam, "single"))})
        for end, matched in (
            (at.isoformat(timespec="seconds"), True),
            (at.replace(microsecond=0).isoformat(timespec="milliseconds"), False),
            (at.isoformat(timespec="milliseconds"), True),
            (timezone.localtime(at).isoformat(timespec="seconds"), True),
            (timezone.localtime(at).replace(tzinfo=None).isoformat(timespec="seconds"), True),
            ((at - timedelta(milliseconds=1)).isoformat(timespec="milliseconds"), False),
        ):
            with self.subTest(end=end):
                self.query.reset_mock()
                result = self.post({"risk_ids": ["iam"], "end_time": end})
                row = result.data["results"][0]
                if not matched:
                    self.query.assert_not_called()
                    self.assertEqual(row["events"], [])
                    self.assertEqual(row["total"], 0)
                    continue
                self.assertEqual([event["event_id"] for event in row["events"]], ["single"])
                for (sql,) in self.batch_sql():
                    self.assertIn(f"dteventtimestamp>={millis(at)}", sql)
                    self.assertIn(f"dteventtimestamp<{millis(at) + 1}", sql)

    def test_fractional_start_within_the_final_second(self):
        start = self.iam.event_time.replace(microsecond=616000)
        self.query.return_value = response(**{"0": bucket()})
        result = self.post(
            {"risk_ids": ["iam"], "start_time": start.isoformat(), "end_time": start.isoformat(timespec="seconds")}
        )
        self.assertEqual(result.status_code, 200)
        for (sql,) in self.batch_sql():
            self.assertIn(f"dteventtimestamp>={millis(start)}", sql)
            self.assertIn(f"dteventtimestamp<{millis(start) + 384}", sql)

    def test_request_end_only_extends_the_specified_second(self):
        start = self.iam.event_time
        self.query.return_value = response(**{"0": bucket(self.hit(self.iam, "first"))})
        for precision, stop in (("seconds", 1000), ("milliseconds", 1)):
            with self.subTest(precision=precision):
                self.query.reset_mock()
                self.post({"risk_ids": ["iam"], "end_time": start.isoformat(timespec=precision)})
                for (sql,) in self.batch_sql():
                    self.assertIn(f"dteventtimestamp<{millis(start) + stop}", sql)

    def test_historical_window_keeps_original_start(self):
        start = self.now - timedelta(days=365)
        Risk.objects.filter(pk=self.iam.pk).update(event_time=start, event_end_time=start)
        self.iam.refresh_from_db()
        self.query.return_value = response(**{"0": bucket(self.hit(self.iam, "historical"))})
        row = self.tool.request(risk_ids=["iam"])["results"][0]
        self.assertEqual(row["events"][0]["event_id"], "historical")
        for (sql,) in self.batch_sql():
            self.assertIn(f"dteventtimestamp>={millis(start)}", sql)
            self.assertIn(f"dteventtimestamp<{millis(start) + 1}", sql)

    def test_deep_page_uses_per_bucket_offset_and_preserves_totals(self):
        self.query.return_value = response(
            **{"0": bucket(self.hit(self.iam, "100"), self.hit(self.iam, "099"), total=103), "1": bucket(total=1)}
        )
        rows = self.tool.request(risk_ids=["iam", "local"], page=51, page_size=2, per_risk_limit=0)["results"]
        data_sql, count_sql = self.batch_sql()
        self.assertEqual(len(data_sql), 2)
        self.assertEqual(len(count_sql), 2)
        for sql in data_sql:
            self.assertIn("limit2offset100", sql)
        for sql in count_sql:
            self.assertNotIn("offset", sql)
        self.assertEqual((rows[0]["page"], rows[0]["num_pages"], rows[0]["total"]), (51, 52, 103))
        self.assertEqual([event["event_id"] for event in rows[0]["events"]], ["100", "099"])
        self.assertEqual(rows[1]["total"], 1)
        self.assertEqual(rows[1]["events"], [])

    def test_reject_target_and_invalid_controls_before_query(self):
        for params in (
            {"index_set_id": "x"},
            {"storage_cluster_id": "x"},
            {"scroll": "x"},
            {"namespace": "x"},
            {"unknown": "x"},
            {"event_data_mode": "custom"},
            {"event_data_fields": ["x"]},
            {"page": 0},
            {"per_risk_limit": -1},
            {"start_time": "2026-02-01", "end_time": "2026-01-01"},
        ):
            with self.subTest(params=params), self.assertRaises(InvalidRiskQuery) as error:
                self.tool.request(risk_ids=["iam"], **params)
            self.assertEqual(str(error.exception.code), "2928001")
        self.iam_filter.assert_not_called()
        self.query.assert_not_called()

    def test_backend_errors_are_sanitized(self):
        unknown = response(**{"0": bucket(self.hit(self.iam, "unknown"))})
        unknown[0]["list"][0]["risk_bucket"] = 1
        for result, error, status, code in (
            (TimeoutError("internal"), RiskQueryTimeout, 504, "2928004"),
            (RuntimeError("internal"), RiskQueryFailed, 502, "2928005"),
            (response(), RiskQueryFailed, 502, "2928005"),
            (unknown, RiskQueryFailed, 502, "2928005"),
        ):
            self.query.side_effect = [result]
            with self.subTest(result=result), self.assertRaises(error) as captured:
                self.tool.request(risk_ids=["iam"])
            self.assertEqual(captured.exception.STATUS_CODE, status)
            self.assertEqual(str(captured.exception.code), code)
            self.assertNotIn("internal", str(captured.exception))

    def test_response_limit_measures_utf8_bytes(self):
        self.query.return_value = response(**{"0": bucket(self.hit(self.iam, "a"))})
        data = self.tool.request(risk_ids=["iam"])
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        with override_settings(MCP_MAX_RESPONSE_BYTES=len(raw.encode())):
            self.assertEqual(self.tool.request(risk_ids=["iam"]), data)
        with override_settings(MCP_MAX_RESPONSE_BYTES=len(raw)), self.assertRaises(RiskResponseTooLarge) as error:
            self.tool.request(risk_ids=["iam"])
        self.assertEqual(error.exception.STATUS_CODE, 413)
        self.assertEqual(str(error.exception.code), "2928003")

    def test_missing_end_extends_only_open_risk_until_now(self):
        row = Risk.objects.filter(pk=self.iam.pk)
        row.update(event_end_time=None)
        later = self.hit(self.iam, "later", dtEventTimeStamp=millis(self.now))
        self.query.return_value = response(**{"0": bucket(later)})
        with patch.object(timezone, "now", return_value=self.now):
            data = self.tool.request(risk_ids=["iam"])
            self.assertEqual(data["results"][0]["events"][0]["event_id"], "later")
            future = self.hit(self.iam, "future", dtEventTimeStamp=millis(self.now) + 1)
            self.query.return_value = response(**{"0": bucket(future)})
            with self.assertRaises(RiskQueryFailed):
                self.tool.request(risk_ids=["iam"])
        row.update(status=RiskStatus.CLOSED)
        self.query.return_value = response(**{"0": bucket(later)})
        with self.assertRaises(RiskQueryFailed):
            self.tool.request(risk_ids=["iam"])
        self.query.return_value = response(**{"0": bucket(self.hit(self.iam, "first"))})
        self.assertEqual(self.tool.request(risk_ids=["iam"])["results"][0]["total"], 1)

    def test_open_competitor_starting_before_query_blocks_ambiguous_event(self):
        other = self.create_overlapping_risk(is_deleted=True)
        Risk._objects.filter(pk=other.pk).update(event_end_time=None)
        start = other.event_time + timedelta(seconds=1)
        hit = self.hit(self.iam, "later", dtEventTimeStamp=millis(start))
        self.query.return_value = response(**{"0": bucket(hit)})
        with self.assertRaises(RiskQueryFailed):
            self.tool.request(risk_ids=["iam"], start_time=start.isoformat())
        Risk._objects.filter(pk=other.pk).update(status=RiskStatus.CLOSED)
        data = self.tool.request(risk_ids=["iam"], start_time=start.isoformat())
        self.assertEqual(data["results"][0]["events"][0]["event_id"], "later")

    def create_overlapping_risk(self, **kwargs):
        return Risk.objects.create(
            risk_id="overlapping",
            strategy=self.iam.strategy,
            raw_event_id=self.iam.raw_event_id,
            event_time=self.iam.event_time + timedelta(seconds=2),
            event_end_time=self.iam.event_end_time + timedelta(seconds=3),
            **kwargs,
        )

    def test_unattributable_overlap_is_excluded_even_after_soft_delete(self):
        other = self.create_overlapping_risk(is_deleted=True)
        self.query.return_value = response(**{"0": bucket(self.hit(self.iam, "before"))})
        data = self.tool.request(risk_ids=["iam"])
        self.assertEqual(data["results"][0]["events"][0]["event_id"], "before")
        for (sql,) in self.batch_sql():
            self.assertIn("strategy_rule_idisnull", sql)
            self.assertIn("not", sql)
            self.assertIn(f"dteventtimestamp>={millis(other.event_time)}", sql)
            self.assertIn(f"dteventtimestamp<{millis(self.iam.event_end_time) + 1}", sql)
        for timestamp in (millis(other.event_time), millis(self.iam.event_end_time)):
            hit = self.hit(self.iam, "ambiguous", dtEventTimeStamp=timestamp)
            self.query.return_value = response(**{"0": bucket(hit)})
            with self.subTest(timestamp=timestamp), self.assertRaises(RiskQueryFailed):
                self.tool.request(risk_ids=["iam"])

    def test_distinct_rules_allow_only_unambiguous_events_in_overlap(self):
        Risk.objects.filter(pk=self.iam.pk).update(strategy_rule_id=11)
        other = self.create_overlapping_risk(strategy_rule_id=22)
        timestamp = millis(other.event_time)
        own = self.hit(self.iam, "own", dtEventTimeStamp=timestamp, strategy_rule_id=11)
        self.query.return_value = response(**{"0": bucket(own, self.hit(self.iam, "legacy"))})
        data = self.tool.request(risk_ids=["iam"])
        self.assertEqual([row["event_id"] for row in data["results"][0]["events"]], ["own", "legacy"])
        for (sql,) in self.batch_sql():
            self.assertIn("strategy_rule_idisnull", sql)
            self.assertIn("strategy_rule_id=11", sql)
            self.assertIn("not", sql)
            self.assertIn(f"dteventtimestamp>={timestamp}", sql)
            self.assertIn(f"dteventtimestamp<{millis(self.iam.event_end_time) + 1}", sql)
        for extra in ({}, {"strategy_rule_id": 22}):
            hit = self.hit(self.iam, "other", dtEventTimeStamp=timestamp, **extra)
            self.query.return_value = response(**{"0": bucket(hit)})
            with self.subTest(extra=extra), self.assertRaises(RiskQueryFailed):
                self.tool.request(risk_ids=["iam"])

    @override_settings(MCP_RISK_MAX_TOTAL_EVENT_WINDOW=12)
    def test_total_window_uses_distinct_ids_and_effective_per_risk_limit(self):
        params = {"risk_ids": ["iam", "local", "iam"], "page": 2, "page_size": 20}
        with self.assertRaises(InvalidRiskQuery):
            self.tool.request(**params, per_risk_limit=4)
        self.iam_filter.assert_not_called()
        self.query.assert_not_called()
        self.query.return_value = response(**{"0": bucket(), "1": bucket()})
        self.assertEqual(self.tool.request(**params, per_risk_limit=3)["requested_count"], 2)
        with override_settings(MCP_RISK_MAX_TOTAL_EVENT_WINDOW=0):
            self.assertEqual(self.tool.request(**params, per_risk_limit=4)["returned_count"], 2)
