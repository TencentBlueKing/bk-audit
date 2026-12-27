"""在内存中执行 BKBase 生成的计数和分页 SQL，验证事件只挂到可确定归属的风险。"""

import json
import sqlite3
from types import SimpleNamespace

from django.test import SimpleTestCase
from sqlglot import parse_one

from services.web.risk.constants import EventFilterOperator
from services.web.risk.converter.bkbase import (
    BkBaseEventJoiner,
    BkBaseFieldResolver,
    BkBaseQueryComponentsBuilder,
    FinalSelectAssembler,
)
from services.web.risk.exceptions import RiskEventRuleMismatch


class TestBkBaseEventOwnership(SimpleTestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.create_function("JSON_EXTRACT_STRING", 2, lambda data, path: json.loads(data)[path.removeprefix("$.")])
        # 时间列使用合成的 Unix 秒值，保持生成 SQL 的毫秒换算与边界判断。
        self.db.create_function("UNIX_TIMESTAMP", 1, lambda seconds: seconds)
        self.db.create_function("CONCAT_WS", -1, lambda sep, *values: sep.join(values))
        self.db.executescript(
            """
            CREATE TABLE risk (
                risk_id TEXT, strategy_id INTEGER, raw_event_id TEXT, event_time INTEGER, event_end_time INTEGER,
                event_time_timestamp INTEGER, event_end_time_timestamp INTEGER,
                scene_id INTEGER, visible INTEGER, is_deleted INTEGER, status TEXT
            );
            CREATE TABLE risk_event (
                event_id TEXT, strategy_id INTEGER, raw_event_id TEXT, dteventtimestamp INTEGER,
                strategy_rule_id INTEGER, event_data TEXT
            );
            """
        )
        # 与存量资产表一致，策略规则只能从本页 ORM 风险对象取得。
        self.rules = {}
        self.add_risk("A", 10, 20, rule=1, scene=1, visible=True)

    def add_risk(self, key, start, end, *, rule, scene=2, visible=False, deleted=False):
        self.rules[key] = rule
        self.db.execute(
            "INSERT INTO risk VALUES (?, 7, 'raw', ?, ?, ?, ?, ?, ?, ?, 'new')",
            (key, start, end, start * 1000, end * 1000, scene, visible, deleted),
        )

    def add_event(self, key, time, rule, *, raw="raw", strategy=7, flag="hit", ms=0, **data):
        self.db.execute(
            "INSERT INTO risk_event VALUES (?, ?, ?, ?, ?, ?)",
            (key, strategy, raw, time * 1000 + ms, rule, json.dumps({"flag": flag, "source": key, **data})),
        )

    def execute_query(self, query):
        return self.db.execute(query.sql(dialect="mysql").replace("CURRENT_TIMESTAMP()", "99"))

    def read_page(self, offset=0, *, order="risk_id", groups=None):
        order_fields = [order]
        groups = groups or {}
        resolver = BkBaseFieldResolver(
            order_fields=order_fields,
            event_filters=[{"field": "flag", "operator": EventFilterOperator.EQUAL.value, "value": "hit"}],
            duplicate_field_map=groups,
        )
        base = parse_one(
            "SELECT risk_id, strategy_id, raw_event_id, event_time, event_end_time FROM risk WHERE visible = 1"
        )
        components = BkBaseQueryComponentsBuilder(resolver, groups, None, "risk_event").build(base)
        assembler = FinalSelectAssembler(resolver)
        count = assembler.assemble_count_query(components.base_query, components.matched_event)
        data = assembler.assemble_data_query(
            components.base_query, components.matched_event, order_fields=order_fields, limit=1, offset=offset
        )
        actual_total = self.execute_query(count).fetchone()[0]
        rows = [dict(row) for row in self.execute_query(data)]
        risks = [SimpleNamespace(risk_id=row["risk_id"], strategy_rule_id=self.rules[row["risk_id"]]) for row in rows]
        BkBaseEventJoiner(None).attach_events(risks, rows)
        page = [(risk.risk_id, risk.filtered_event_data["source"]) for risk in risks]
        return actual_total, page

    def assert_page(self, total, expected, offset=0, *, order="risk_id", groups=None):
        self.assertEqual(self.read_page(offset, order=order, groups=groups), (total, expected))

    def test_same_rule_across_scenes_is_ambiguous_only_during_overlap(self):
        self.add_risk("B", 15, 25, rule=1)
        self.add_event("ambiguous", 17, 1)
        self.assert_page(0, [])
        self.add_event("own", 12, 1)
        self.assert_page(1, [("A", "own")])

    def test_deleted_risk_can_still_have_events(self):
        self.add_risk("B", 15, 25, rule=1, deleted=True)
        self.add_event("ambiguous", 17, 1)
        self.assert_page(0, [])

    def test_overlapping_windows_are_excluded_even_with_explicit_event_rule(self):
        self.add_risk("B", 15, 25, rule=2, scene=1)
        self.add_event("other", 19, 2)
        self.assert_page(0, [])
        self.add_event("unknown", 18, None)
        self.assert_page(0, [])
        self.add_event("overlap", 17, 1)
        self.assert_page(0, [])
        self.add_event("own", 12, 1)
        self.assert_page(1, [("A", "own")])

    def test_missing_rule_outside_overlap_and_unrelated_keys(self):
        self.add_risk("B", 15, 25, rule=None)
        self.add_event("different_raw", 12, 1, raw="other")
        self.add_event("different_strategy", 12, 1, strategy=8)
        self.assert_page(0, [])
        self.add_event("legacy", 13, None)
        self.add_event("ambiguous", 17, 1)
        self.assert_page(1, [("A", "legacy")])

    def test_reused_raw_id_across_windows_preserves_both_pages(self):
        self.add_risk("B", 30, 40, rule=1, visible=True)
        self.add_event("old", 15, 1)
        self.add_event("ignored", 34, 1, flag="miss")
        self.assert_page(1, [("A", "old")])
        self.add_event("new", 35, 1)
        self.assert_page(2, [("A", "old")])
        self.assert_page(2, [("B", "new")], offset=1)

    def test_invisible_new_risk_does_not_suppress_old_match(self):
        self.add_risk("B", 30, 40, rule=1)
        self.add_event("old", 15, 1)
        self.add_event("new", 35, 1)
        self.assert_page(1, [("A", "old")])

    def test_millisecond_boundaries_are_inclusive(self):
        self.db.execute("UPDATE risk SET event_time_timestamp = 10321, event_end_time_timestamp = 20456")
        self.add_event("before", 10, 1, ms=320)
        self.add_event("after", 20, 1, ms=457)
        self.assert_page(0, [])
        self.add_event("first", 10, 1, ms=321)
        self.assert_page(1, [("A", "first")])
        self.add_event("last", 20, 1, ms=456)
        self.assert_page(1, [("A", "last")])

    def test_second_only_snapshot_includes_whole_last_second(self):
        self.db.execute("UPDATE risk SET event_time_timestamp = NULL, event_end_time_timestamp = NULL")
        self.add_event("before", 9, 1, ms=999)
        self.add_event("after", 21, 1)
        self.assert_page(0, [])
        self.add_event("last", 20, 1, ms=999)
        self.assert_page(1, [("A", "last")])

    def test_closed_risk_without_end_does_not_hide_later_risk(self):
        self.db.execute("UPDATE risk SET event_end_time = NULL, event_end_time_timestamp = NULL, status = 'closed'")
        self.add_risk("B", 30, 40, rule=1, visible=True)
        self.add_event("new", 35, 1)
        self.assert_page(1, [("B", "new")])
        self.add_event("first", 10, 1)
        self.assert_page(2, [("A", "first")])
        self.assert_page(2, [("B", "new")], offset=1)

    def test_open_risk_without_end_includes_current_second(self):
        self.db.execute("UPDATE risk SET event_end_time = NULL, event_end_time_timestamp = NULL")
        self.add_event("now", 99, 1, ms=999)
        self.add_event("future", 100, 1)
        self.assert_page(1, [("A", "now")])

    def test_closed_second_only_snapshot_preserves_first_second(self):
        self.db.execute(
            "UPDATE risk SET event_time_timestamp = NULL, event_end_time = NULL, "
            "event_end_time_timestamp = NULL, status = 'closed'"
        )
        self.add_event("first", 10, 1, ms=345)
        self.add_event("later", 11, 1)
        self.assert_page(1, [("A", "first")])

    def test_missing_snapshot_rule_is_checked_against_current_risk(self):
        row = {"risk_id": "A", "__matched_rule_id": "123", "__matched_event_data": {"v": 1}}
        joiner = BkBaseEventJoiner(None)
        for rule in (None, 124):
            risk = SimpleNamespace(risk_id="A", strategy_rule_id=rule)
            with self.assertRaises(RiskEventRuleMismatch):
                joiner.attach_events([risk], [row])
            self.assertFalse(hasattr(risk, "filtered_event_data"))
        risk = SimpleNamespace(risk_id="A", strategy_rule_id=123)
        joiner.attach_events([risk], [row])
        self.assertEqual(risk.filtered_event_data, {"v": 1})

    def test_rule_id_matches_the_full_foreign_key(self):
        self.rules["A"] = 123456789012345678
        self.add_event("wrong", 11, 123456789012345679)
        with self.assertRaises(RiskEventRuleMismatch):
            self.read_page()
        self.add_event("own", 12, 123456789012345678)
        self.assert_page(1, [("A", "own")])

    def test_rule_mismatch_rejects_the_affected_page(self):
        self.add_risk("B", 30, 40, rule=2, visible=True)
        self.add_event("own", 12, 1)
        self.add_event("wrong", 32, 3)
        # 计数按唯一时间窗，只有翻到对应页才有该风险的真实外键可供复核。
        self.assert_page(2, [("A", "own")])
        with self.assertRaises(RiskEventRuleMismatch):
            self.read_page(offset=1)

    def test_missing_and_blank_risk_rules_cannot_disambiguate_overlaps(self):
        self.add_risk("B", 15, 25, rule=2)
        self.add_event("unique", 12, None)
        self.add_event("ambiguous", 17, 1)
        for rule in (None, ""):
            with self.subTest(rule=rule):
                self.rules["A"] = rule
                self.assert_page(1, [("A", "unique")])

    def test_event_order_uses_latest_match_per_group_per_risk(self):
        self.add_risk("B", 30, 40, rule=1, visible=True)
        self.add_event("stale", 11, 1, team="x", priority="a")
        self.add_event("winner", 12, 1, team="y", priority="b")
        self.add_event("latest", 13, 1, team="x", priority="d")
        self.add_event("other", 31, 1, team="y", priority="c")
        order = "event_data.priority"
        groups = {7: {"data": ["team"]}}
        self.assert_page(2, [("A", "winner")], order=order, groups=groups)
        self.assert_page(2, [("B", "other")], offset=1, order=order, groups=groups)
        self.assert_page(2, [("A", "latest")], offset=1, order=order)
