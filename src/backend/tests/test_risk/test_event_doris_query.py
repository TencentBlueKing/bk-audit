"""风险事件对外查询的存储、时间窗口与数据保护契约。"""
from unittest import mock

from bk_resource import api
from django.test import TestCase, override_settings
from rest_framework.exceptions import ValidationError

from apps.exceptions import MetaConfigNotExistException
from apps.meta.constants import (
    SENSITIVE_REPLACE_VALUE,
    ConfigLevelChoices,
    SensitiveResourceTypeEnum,
    SensitiveUserData,
)
from apps.meta.models import GlobalMetaConfig, SensitiveObject
from services.web.databus.constants import DORIS_EVENT_BKBASE_RT_ID_KEY
from services.web.risk.handlers.event import EventHandler


@override_settings(TIME_ZONE="Asia/Shanghai")
class TestEventDorisQuery(TestCase):
    def setUp(self):
        GlobalMetaConfig.set(
            DORIS_EVENT_BKBASE_RT_ID_KEY, " 591_events.doris ", ConfigLevelChoices.NAMESPACE.value, "demo"
        )
        self.bulk = self.enterContext(mock.patch.object(api.bk_base.query_sync, "bulk_request"))
        self.bulk.return_value = [{"list": []}, {"list": [{"count": "21"}]}]
        self.es = self.enterContext(mock.patch.object(api.bk_log, "es_query_search"))

    def search(self, **fields):
        params = dict(
            namespace="demo", start_time="2025-01-01T15:59:59Z", end_time="2025-01-01 23:59:59", page=2, page_size=10
        )
        return EventHandler.search_event(**{**params, **fields})

    def test_old_event_is_not_clipped_and_count_uses_the_same_filters(self):
        response = self.search(
            strategy_id="17,18",
            operator="a,b",
            raw_event_id="a,b",
            event_source="x\\'y",
            scope_type="scene",
            scope_id="3",
        )
        self.es.assert_not_called()
        self.assertEqual(response, {"page": 2, "num_pages": 3, "total": 21, "results": []})
        data, count = self.bulk.call_args.args[0]
        for request in (data, count):
            self.assertEqual(request["prefer_storage"], "doris")
            sql = request["sql"]
            self.assertIn("FROM 591_events WHERE", sql)
            self.assertIn("`thedate`>='20250101' AND `thedate`<='20250101'", sql)
            self.assertIn("`dtEventTimeStamp`>=1735747199000 AND `dtEventTimeStamp`<1735747200000", sql)
            self.assertIn("`strategy_id` IN (17,18)", sql)
            self.assertIn("`operator` IN ('a','b')", sql)
            self.assertIn("`raw_event_id`='a,b'", sql)
            self.assertIn("`event_source`='x\\\\''y'", sql)
            self.assertNotIn("scope_", sql)
        self.assertIn("ORDER BY `dtEventTimeStamp` DESC,`event_id` DESC LIMIT 10 OFFSET 10", data["sql"])
        self.assertIn("COUNT(*)", count["sql"])
        self.assertNotIn("ORDER BY", count["sql"])

    def test_explicit_half_open_midnight_and_precise_inclusive_bounds(self):
        self.search(end_time="2025-01-02 00:00:00", include_end_time="false")
        sql = self.bulk.call_args.args[0][0]["sql"]
        self.assertIn("`dtEventTimeStamp`<1735747200000", sql)
        self.assertIn("`thedate`<='20250101'", sql)
        self.search(
            start_time="2025-01-01 23:59:59.123",
            end_time="2025-01-01T16:00:00.456Z",
            sort_list="dtEventTimeStamp,event_id",
        )
        sql = self.bulk.call_args.args[0][0]["sql"]
        self.assertIn("`dtEventTimeStamp`>=1735747199123 AND `dtEventTimeStamp`<1735747200457", sql)
        self.assertIn("`thedate`<='20250102'", sql)
        self.assertIn("ORDER BY `dtEventTimeStamp` ASC,`event_id` ASC", sql)

    def test_fractional_start_within_the_final_second(self):
        start = "2025-01-01T15:59:59.616Z"
        end = "2025-01-01 23:59:59"
        for upper, inclusive in ((end, False), (end + ".000", True)):
            result = self.search(start_time=start, end_time=upper, include_end_time=inclusive)
            self.assertEqual(result["total"], 0)
        self.bulk.assert_not_called()

        self.search(start_time=start, end_time=end)
        self.bulk.assert_called_once()
        for request in self.bulk.call_args.args[0]:
            self.assertIn("`dtEventTimeStamp`>=1735747199616 AND `dtEventTimeStamp`<1735747200000", request["sql"])

    def test_inclusive_end_preserves_explicit_zero_milliseconds(self):
        for end in (
            "2025-01-02 00:00:00.000",
            "2025-01-01T16:00:00.000Z",
            "2025-01-02T00:00:00.000+08:00",
            "20250102T000000.000+08:00",
        ):
            with self.subTest(end=end):
                self.search(end_time=end)
                self.assertIn("`dtEventTimeStamp`<1735747200001", self.bulk.call_args.args[0][0]["sql"])

    def test_empty_windows_do_not_call_bkbase(self):
        for kwargs in ({"include_end_time": False}, {"start_time": "2025-01-02"}):
            self.assertEqual(self.search(**kwargs), {"page": 2, "num_pages": 0, "total": 0, "results": []})
        self.bulk.assert_not_called()

    def test_invalid_search_parameters_never_reach_bkbase(self):
        for kwargs in (
            {"bad`name": "1"},
            {"strategy_id": "1,abc"},
            {"sort_list": "gseIndex"},
            {"manual_event_id": "7"},
            {"operator": ["bad"]},
            {"start_time": "bad"},
            {"sort_list": "operator DESC"},
            {"query_string": "abc"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValidationError):
                self.search(**kwargs)
        self.bulk.assert_not_called()

    def test_missing_result_table_fails_closed(self):
        with self.assertRaises(MetaConfigNotExistException):
            self.search(namespace="unconfigured")
        self.bulk.assert_not_called()

    def test_json_is_parsed_and_private_fields_removed(self):
        SensitiveObject._objects.create(
            name="private",
            system_id=SensitiveUserData.SYSTEM_ID,
            resource_type=SensitiveResourceTypeEnum.RESOURCE.value,
            resource_id=SensitiveUserData.RESOURCE_ID,
            fields=[{"field_name": "event_data.secret"}],
            is_private=True,
        )
        self.bulk.return_value = [
            {
                "list": [
                    {"event_data": '{"name":"ok","secret":"private"}', "dteventtimestamp": 1735747199000},
                    {"event_data": "malformed"},
                ]
            },
            {"list": [{"count": 2}]},
        ]
        self.assertEqual(
            self.search(page=1)["results"],
            [
                {"event_data": {"name": "ok"}, "dtEventTimeStamp": 1735747199000, "log": SENSITIVE_REPLACE_VALUE},
                {"event_data": {}, "log": SENSITIVE_REPLACE_VALUE},
            ],
        )
