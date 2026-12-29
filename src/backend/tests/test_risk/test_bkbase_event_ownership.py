"""在内存中执行 BKBase 生成的计数和分页 SQL，验证同场景共享事件及跨场景隔离。"""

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


class EventOwnershipFixture:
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
                strategy_rule TEXT, scene_id INTEGER, visible INTEGER, is_deleted INTEGER, status TEXT
            );
            CREATE TABLE risk_event (
                event_id TEXT, strategy_id INTEGER, raw_event_id TEXT, dteventtimestamp INTEGER,
                strategy_rule_id INTEGER, event_data TEXT, thedate TEXT
            );
            """
        )
        self.add_risk("A", 10, 20, rule=1, scene=1, visible=True)

    def add_risk(self, key, start, end, *, rule, scene=2, visible=False, deleted=False):
        self.db.execute(
            "INSERT INTO risk VALUES (?, 7, 'raw', ?, ?, ?, ?, ?, ?, ?, ?, 'new')",
            (key, start, end, start * 1000, end * 1000, rule, scene, visible, deleted),
        )

    def add_event(self, key, time, rule, *, raw="raw", strategy=7, flag="hit", ms=0, **data):
        self.db.execute(
            "INSERT INTO risk_event VALUES (?, ?, ?, ?, ?, ?, '19700101')",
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
        risks = [SimpleNamespace(risk_id=row["risk_id"]) for row in rows]
        BkBaseEventJoiner(None).attach_events(risks, rows)
        page = [(risk.risk_id, risk.filtered_event_data["source"]) for risk in risks]
        return actual_total, page

    def assert_page(self, total, expected, offset=0, *, order="risk_id", groups=None):
        self.assertEqual(self.read_page(offset, order=order, groups=groups), (total, expected))


class TestBkBaseEventOwnership(EventOwnershipFixture, SimpleTestCase):
    def test_same_scene_shares_events_without_asset_rule_column(self):
        self.add_risk("B", 15, 25, rule=2, scene=1, visible=True)
        self.db.execute("ALTER TABLE risk DROP COLUMN strategy_rule")
        for rule in (None, 1, 2):
            with self.subTest(rule=rule):
                self.db.execute("DELETE FROM risk_event")
                self.add_event("shared", 17, rule)
                self.assert_page(2, [("A", "shared")])
                self.assert_page(2, [("B", "shared")], offset=1)

    def test_unknown_scene_cannot_share_events(self):
        self.add_risk("B", 15, 25, rule=2, scene=None)
        self.add_event("unknown", 17, None)
        self.assert_page(0, [])

    def test_latest_event_breaks_millisecond_tie_by_event_id(self):
        self.add_event("a", 17, 1, priority="a")
        self.add_event("z", 17, 1, priority="z")
        self.assert_page(1, [("A", "z")], order="event_data.priority")

    def test_tied_event_values_and_timestamps_page_by_descending_risk_id(self):
        self.add_risk("B", 15, 25, rule=2, scene=1, visible=True)
        self.add_event("shared", 17, 1, priority="same")
        self.assert_page(2, [("B", "shared")], order="event_data.priority")
        self.assert_page(2, [("A", "shared")], offset=1, order="event_data.priority")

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

    def test_interleaved_rules_count_and_page_each_risk_once(self):
        self.add_risk("B", 15, 15, rule=2, scene=1, visible=True)
        self.add_event("middle", 15, 2)
        self.assert_page(2, [("A", "middle")])
        self.assert_page(2, [("B", "middle")], offset=1)
        self.add_event("first", 10, 1)
        self.add_event("last", 20, 1)
        self.assert_page(2, [("A", "last")])
        self.assert_page(2, [("B", "middle")], offset=1)

    def test_shared_event_does_not_make_another_risk_visible(self):
        self.add_risk("B", 15, 25, rule=2, scene=1)
        self.add_event("shared", 19, 2)
        self.assert_page(1, [("A", "shared")])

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
