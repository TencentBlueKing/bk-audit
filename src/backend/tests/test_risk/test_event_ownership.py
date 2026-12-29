"""同一组事件执行列表反查、详情、批量 MCP 和报告生成的 SQL。"""
from datetime import datetime, timezone
from unittest.mock import patch

from django.test import TestCase, override_settings

from core.sql.constants import AggregateType, FieldType
from services.web.risk.bksec.render import load_risk_events
from services.web.risk.handlers.event_provider_sql import (
    EventFieldConfig,
    RiskEventAggregateSqlBuilder,
)
from services.web.risk.handlers.event_query import RiskEventDorisQueryService
from services.web.risk.handlers.risk_export_service import RiskExportService
from services.web.risk.mcp_tools.events import ListRiskEventsRequest, list_risk_events
from services.web.risk.models import Risk
from services.web.risk.report.providers import EventProvider
from services.web.risk.resources.event import ListEvent
from services.web.strategy_v2.models import Strategy
from tests.test_risk.test_bkbase_event_ownership import EventOwnershipFixture


def at(seconds):
    return datetime.fromtimestamp(seconds, tz=timezone.utc)


@override_settings(TIME_ZONE="UTC")
class TestRiskEventOwnership(EventOwnershipFixture, TestCase):
    def setUp(self):
        super().setUp()
        Strategy.objects.create(strategy_id=7, strategy_name="ownership", namespace="demo")
        self.risk = Risk.objects.create(
            risk_id="A",
            scene_id=1,
            strategy_id=7,
            raw_event_id="raw",
            strategy_rule_id=1,
            event_time=at(10),
            event_end_time=at(20),
        )
        self.enterContext(patch.object(RiskEventDorisQueryService, "_get_event_table", return_value="risk_event"))
        self.enterContext(patch.object(RiskEventAggregateSqlBuilder, "get_rt_id", return_value="risk_event"))
        self.enterContext(patch("services.web.bkbase.query.query_sync_bulk", side_effect=self.query_events))

    def query_events(self, requests, **kwargs):
        # 执行生成的条件、计数与分页，仅替换 BKBase 传输层。
        return [{"list": [dict(row) for row in self.db.execute(request["sql"])]} for request in requests]

    def assert_events(self, expected):
        self.assert_page(int(bool(expected)), [("A", expected[0])] if expected else [])
        for page in range(1, len(expected) + 2):
            params = ListRiskEventsRequest(risk_ids=["A"], page=page, page_size=1)
            batch = list_risk_events(params, [self.risk])["results"][0]
            detail = ListEvent().request(
                risk_id="A", start_time=at(1).isoformat(), end_time=at(60).isoformat(), page=page, page_size=1
            )
            self.assertEqual(detail["total"], len(expected))
            self.assertEqual(batch["total"], len(expected))
            for rows in (detail["results"], batch["events"]):
                self.assertEqual([row["event_id"] for row in rows], expected[page - 1 : page])

        export = RiskExportService(username="reader", risk_ids=["A"])
        exported = ListEvent().request(export._build_event_query_params(self.risk))
        self.assertEqual([r["event_id"] for r in exported["results"]], expected)
        self.assertEqual([r["event_id"] for r in load_risk_events(self.risk)], expected[::-1])

        report = RiskEventAggregateSqlBuilder(self.risk)
        fields = [EventFieldConfig(field_type=FieldType.STRING, raw_name="event_id", display_name="event_id")]
        count = [
            EventFieldConfig(
                field_type=FieldType.STRING, raw_name="event_id", display_name="n", aggregate=AggregateType.COUNT
            )
        ]
        self.assertEqual(self.db.execute(report.build_count_sql()).fetchone()[0], len(expected))
        self.assertEqual(self.db.execute(report.build_aggregate_sql(count)).fetchone()[0], len(expected))
        self.assertEqual([r[0] for r in self.db.execute(report.build_latest_sql(fields))], expected[:1])
        self.assertEqual([r[0] for r in self.db.execute(report.build_first_sql(fields))], expected[-1:])

    def test_closed_without_end(self):
        self.db.execute("UPDATE risk SET event_end_time=NULL,event_end_time_timestamp=NULL,status='closed'")
        self.risk.event_end_time = None
        self.risk.status = "closed"
        self.risk.save()
        self.add_competitor(1, start=30)
        self.add_event("first", 10, 1)
        self.add_event("other", 35, 1)
        self.assert_events(["first"])

    def add_competitor(self, rule, start=15, deleted=True, scene=2):
        self.add_risk("B", start, 40, rule=rule, deleted=deleted, scene=scene)
        Risk.objects.create(
            risk_id="B",
            scene_id=scene,
            strategy_id=7,
            raw_event_id="raw",
            strategy_rule_id=rule,
            event_time=at(start),
            event_end_time=at(40),
            is_deleted=deleted,
        )

    def test_distinct_rule_overlap(self):
        self.add_competitor(2)
        self.add_event("first", 11, None)
        self.add_event("own", 16, 1)
        self.add_event("ambiguous", 17, None)
        self.add_event("other", 18, 2)
        self.assert_events(["first"])

    def test_same_rule_overlap(self):
        self.add_competitor(1)
        self.add_event("own", 11, 1)
        self.add_event("ambiguous", 17, 1)
        self.assert_events(["own"])

    def test_millisecond_window(self):
        self.db.execute("UPDATE risk SET event_time_timestamp=10123,event_end_time_timestamp=20456")
        self.risk.event_time = at(10.123)
        self.risk.event_end_time = at(20.456)
        self.risk.save()
        self.add_event("before", 10, 1, ms=122)
        self.add_event("first", 10, 1, ms=123)
        self.add_event("last", 20, 1, ms=456)
        self.add_event("after", 20, 1, ms=457)
        self.assert_events(["last", "first"])

    def test_invisible_competitor_without_rule(self):
        self.add_competitor(None, deleted=False)
        self.add_event("ambiguous", 17, 1)
        self.assert_events([])

    def test_same_scene_shares_events_regardless_of_rule(self):
        self.add_competitor(2, deleted=False, scene=1)
        self.add_event("legacy", 16, None)
        self.add_event("shared", 17, 2)
        self.assert_events(["shared", "legacy"])

    def test_open_without_end(self):
        self.db.execute("UPDATE risk SET event_end_time=NULL,event_end_time_timestamp=NULL")
        self.risk.event_end_time = None
        self.risk.save()
        self.add_event("own", 25, None)
        self.assert_events(["own"])

    def test_same_second_reuse(self):
        self.db.execute("UPDATE risk SET event_end_time_timestamp=20123")
        self.risk.event_end_time = at(20.123)
        self.risk.save()
        self.add_competitor(1, start=20)
        self.db.execute("UPDATE risk SET event_time_timestamp=20124 WHERE risk_id='B'")
        Risk._objects.filter(pk="B").update(event_time=at(20.124))
        self.add_event("own", 20, 1, ms=123)
        self.add_event("other", 20, 1, ms=124)
        self.assert_events(["own"])

    def test_report_fields_share_one_overlap_query(self):
        provider = EventProvider(risk_id="A")
        self.assertEqual(provider.risk, self.risk)
        with self.assertNumQueries(1):
            for aggregate in ("first", "latest", "count"):
                sql = provider._build_sql("source", {"aggregate": aggregate})
                self.assertNotIn("strategy_rule_id", sql)

    def test_exact_second_risk_does_not_claim_the_rest_of_that_second(self):
        self.add_event("own", 20, 1)
        self.add_event("after", 20, 1, ms=1)
        self.assert_events(["own"])

    def test_primary_rule_absent_does_not_restrict_events(self):
        self.db.execute("UPDATE risk SET strategy_rule=NULL")
        self.risk.strategy_rule_id = None
        self.risk.save()
        self.add_event("legacy", 12, None)
        self.add_event("explicit", 13, 1)
        self.assert_events(["explicit", "legacy"])
