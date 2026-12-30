# -*- coding: utf-8 -*-
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

from bk_resource import api
from django.conf import settings
from django.db.models import Q
from django.test import TestCase, override_settings
from django.urls import resolve
from rest_framework.test import APIRequestFactory

from apps.exceptions import MetaConfigNotExistException
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from core.exceptions import ApiResultError
from services.web.databus.constants import (
    DORIS_EVENT_BKBASE_RT_ID_KEY,
    PluginSceneChoices,
)
from services.web.databus.models import CollectorPlugin
from services.web.query.utils.time_range import parse_log_time
from services.web.risk.bksec.render import (
    EventNamespace,
    load_risk_events,
    render_value,
)
from services.web.risk.constants import (
    BKAUDIT_EVENT_RT_INDEX_SET_ID,
    EVENT_ES_CLUSTER_ID_KEY,
    RISK_SYNC_SCROLL,
    RISK_SYNC_START_TIME_KEY,
)
from services.web.risk.handlers.event import EventHandler
from services.web.risk.handlers.event_provider_sql import RiskEventAggregateSqlBuilder
from services.web.risk.handlers.risk import RiskHandler
from services.web.risk.models import ManualEvent, Risk
from services.web.risk.resources.event import ListEvent
from services.web.risk.tasks import _sync_manual_event_status
from services.web.strategy_v2.constants import (
    RiskLevel,
    StrategyStatusChoices,
    StrategyType,
)
from services.web.strategy_v2.models import Strategy
from tests.test_query.constants import PLUGIN_DATA


@override_settings(DEFAULT_MAX_RETRY=3, DEFAULT_RETRY_SLEEP_TIME=0, DEFAULT_MAX_RETRY_SLEEP_TIME=0)
class TestEventHandlerSearch(TestCase):
    index_set_id = 21
    cluster_id = 22
    now = "2026-06-24 12:00:00"

    @classmethod
    def setUpTestData(cls):
        CollectorPlugin.objects.create(**{**PLUGIN_DATA, "retention": 2})
        cls.event_plugin = CollectorPlugin.objects.create(
            **{
                **PLUGIN_DATA,
                "index_set_id": cls.index_set_id,
                "collector_plugin_name_en": "risk_event",
                "plugin_scene": PluginSceneChoices.EVENT.value,
                "retention": 10,
            }
        )
        GlobalMetaConfig.set(BKAUDIT_EVENT_RT_INDEX_SET_ID, cls.index_set_id)
        GlobalMetaConfig.set(EVENT_ES_CLUSTER_ID_KEY, cls.cluster_id)
        GlobalMetaConfig.set(
            DORIS_EVENT_BKBASE_RT_ID_KEY, "591_events", ConfigLevelChoices.NAMESPACE.value, settings.DEFAULT_NAMESPACE
        )
        cls.strategy = Strategy.objects.create(
            namespace=settings.DEFAULT_NAMESPACE,
            strategy_name="event-search",
            risk_level=RiskLevel.MIDDLE.value,
        )
        cls.risk = Risk.objects.create(
            raw_event_id="raw-event",
            strategy=cls.strategy,
            event_time=parse_log_time("2026-06-19 09:00:00"),
            event_end_time=parse_log_time("2026-06-19 09:00:00"),
        )

    def setUp(self):
        self.enterContext(mock.patch("django.utils.timezone.now", return_value=parse_log_time(self.now)))
        self.sleep = self.enterContext(mock.patch("core.utils.retry.time.sleep"))
        self.search = self.enterContext(mock.patch.object(api.bk_log, "es_query_search"))
        self.doris = self.enterContext(mock.patch.object(api.bk_base.query_sync, "bulk_request"))
        self.scroll = self.enterContext(mock.patch.object(api.bk_log, "es_query_scroll"))

    @staticmethod
    def params(**overrides):
        return {
            "namespace": settings.DEFAULT_NAMESPACE,
            "start_time": "2026-06-19 00:00:00",
            "end_time": "2026-06-20 00:00:00",
            "page": 1,
            "page_size": 10,
            **overrides,
        }

    @staticmethod
    def response(*events, total=None, scroll_id=None):
        return {
            "hits": {
                "hits": [{"_source": event} for event in events],
                "total": len(events) if total is None else total,
            },
            "_scroll_id": scroll_id,
        }

    def test_event_uses_its_own_retention_and_configured_target(self):
        self.search.return_value = self.response({"event_id": "kept"})
        result = EventHandler.search_event_es(**self.params(start_time="2026-06-10 00:00:00"))

        self.assertEqual(result["total"], 1)
        sent = self.search.call_args.kwargs
        self.assertEqual(sent["start_time"], "2026-06-14 12:00:00")
        self.assertEqual(sent["end_time"], "2026-06-20 00:00:00")
        self.assertEqual(sent["index_set_id"], self.index_set_id)
        self.assertEqual(sent["storage_cluster_id"], self.cluster_id)
        self.assertTrue(sent["use_time_range"])

    def test_history_uses_doris_while_model_sync_keeps_es_retention(self):
        self.doris.return_value = [{"list": [{"event_id": "old-event"}]}, {"list": [{"count": 1}]}]
        with mock.patch("django.utils.timezone.now", return_value=parse_log_time("2026-08-01 12:00:00")):
            response = self.event_list("/api/v1/events/")
            synced = RiskHandler().load_events(datetime(2026, 6, 19, 9), datetime(2026, 6, 19, 10))
        self.assertEqual(response.status_code, 200)
        self.assertEqual([event["event_id"] for event in response.data["results"]], ["old-event"])
        self.assertEqual(synced, [])
        self.search.assert_not_called()

    def test_invalid_event_retention_is_rejected_before_bklog(self):
        for retention in (0, -2):
            with self.subTest(retention=retention):
                CollectorPlugin.objects.filter(pk=self.event_plugin.pk).update(retention=retention)
                with self.assertRaises(MetaConfigNotExistException):
                    EventHandler.search_event_es(**self.params())

        self.search.assert_not_called()

    def test_fractional_start_keeps_events_in_the_first_second(self):
        hit_time = parse_log_time("2026-06-19 09:00:00.500")

        def search_bklog(**params):
            if parse_log_time(params["start_time"]) <= hit_time < parse_log_time(params["end_time"]):
                return self.response({"event_id": "first-second"})
            return self.response()

        self.search.side_effect = search_bklog
        page = EventHandler.search_event_es(
            **self.params(start_time="2026-06-19 09:00:00.125", end_time="2026-06-19 09:00:01")
        )

        self.assertEqual(page["results"], [{"event_id": "first-second"}])
        self.assertEqual(self.search.call_args.kwargs["start_time"], "2026-06-19 09:00:00")

    def test_same_second_half_open_window_skips_bklog(self):
        result = EventHandler.search_all_event(
            **self.params(
                start_time="2026-06-19 09:00:00.125", end_time="2026-06-19 09:00:00.875", include_end_time=False
            )
        )

        self.assertEqual(result, [])
        self.search.assert_not_called()
        self.scroll.assert_not_called()

    def test_expired_event_window_stops_before_search_or_scroll(self):
        result = EventHandler.search_all_event(
            **self.params(start_time="2026-06-10 00:00:00", end_time="2026-06-14 12:00:00", include_end_time=False)
        )

        self.assertEqual(result, [])
        self.search.assert_not_called()
        self.scroll.assert_not_called()

    def test_event_index_must_match_configured_event_plugin(self):
        GlobalMetaConfig.set(BKAUDIT_EVENT_RT_INDEX_SET_ID, PLUGIN_DATA["index_set_id"])

        with self.assertRaises(MetaConfigNotExistException):
            EventHandler.search_event_es(**self.params())
        self.search.assert_not_called()

    def test_search_event_retries_transient_query_failure(self):
        self.search.side_effect = [
            RuntimeError("temporary"),
            RuntimeError("temporary"),
            self.response({"event_id": "e"}),
        ]

        self.assertEqual(EventHandler.search_event_es(**self.params())["total"], 1)
        self.assertEqual(self.search.call_count, 3)
        self.assertEqual(self.sleep.call_count, 2)

    def test_search_all_event_does_not_repeat_the_first_page_after_retries_exhausted(self):
        self.search.side_effect = RuntimeError("bklog failed")

        with self.assertRaisesMessage(RuntimeError, "bklog failed"):
            EventHandler.search_all_event(**self.params())
        self.assertEqual(self.search.call_count, 3)
        self.scroll.assert_not_called()

    def test_model_sync_queries_only_eligible_models_before_event_validation(self):
        other_model = Strategy.objects.create(strategy_type=StrategyType.MODEL)
        Strategy.objects.create(strategy_type=StrategyType.RULE)
        Strategy.objects.create(strategy_type=StrategyType.MODEL, status=StrategyStatusChoices.DISABLED)
        Strategy.objects.create(strategy_type=StrategyType.MODEL, status=StrategyStatusChoices.DRAFT)
        self.search.return_value = self.response({"strategy_id": other_model.pk, "raw_event_id": "model-event"})

        with mock.patch.object(RiskHandler, "generate_risk") as generate:
            RiskHandler().generate_risk_from_event(
                datetime(2026, 6, 19, 10), datetime(2026, 6, 19, 11), extra_filter=Q(strategy_type=StrategyType.MODEL)
            )

        generate.assert_called_once()
        self.assertEqual(generate.call_args.args[0]["raw_event_id"], "model-event")
        filters = self.search.call_args.kwargs["filter"]
        self.assertEqual(len(filters), 1)
        self.assertEqual(filters[0]["field"], "strategy_id")
        self.assertEqual(filters[0]["operator"], "is one of")
        self.assertCountEqual(filters[0]["value"], [str(self.strategy.pk), str(other_model.pk)])

    def test_model_sync_without_eligible_models_advances_without_search(self):
        Strategy.objects.filter(pk=self.strategy.pk).update(strategy_type=StrategyType.RULE)
        end = datetime(2026, 6, 19, 11)
        self.search.return_value = self.response()

        RiskHandler().generate_risk_from_event(
            datetime(2026, 6, 19, 10), end, extra_filter=Q(strategy_type=StrategyType.MODEL)
        )

        self.search.assert_not_called()
        self.scroll.assert_not_called()
        self.assertEqual(GlobalMetaConfig.get(RISK_SYNC_START_TIME_KEY), int(end.timestamp()))

    def test_sync_keeps_first_page_target_for_scroll_and_half_open_windows(self):
        first_configuration = self.cluster_id
        self.scroll.side_effect = [self.response({"event_id": "second"}, scroll_id="next-cursor"), self.response()]

        def search_pages(**params):
            if params["start_time"] == "2026-06-19 10:00:00":
                self.assertEqual(params["storage_cluster_id"], first_configuration)
                GlobalMetaConfig.set(EVENT_ES_CLUSTER_ID_KEY, 23)
                return self.response({"event_id": "first"}, total=2, scroll_id="event-cursor")
            self.assertEqual(params["storage_cluster_id"], 23)
            return self.response({"event_id": "boundary"})

        self.search.side_effect = search_pages
        start = datetime(2026, 6, 19, 10)
        middle = datetime(2026, 6, 19, 11)
        end = datetime(2026, 6, 19, 12)
        with mock.patch("services.web.risk.handlers.risk.RISK_SYNC_BATCH_SIZE", 1):
            page_one = RiskHandler().load_events(start, middle)
            page_two = RiskHandler().load_events(middle, end)

        self.assertEqual([event["event_id"] for event in page_one + page_two], ["first", "second", "boundary"])
        first_search, second_search = [call.kwargs for call in self.search.call_args_list]
        self.assertEqual(first_search["index_set_id"], self.index_set_id)
        self.assertEqual(first_search["filter"], [])
        self.assertEqual(first_search["end_time"], second_search["start_time"])
        self.assertIs(first_search["include_end_time"], False)
        self.assertIs(second_search["include_end_time"], False)
        self.assertEqual(first_search["scroll"], RISK_SYNC_SCROLL)
        self.assertEqual(self.scroll.call_count, 2)
        self.assertEqual(
            [call.kwargs["scroll_id"] for call in self.scroll.call_args_list], ["event-cursor", "next-cursor"]
        )
        for call in self.scroll.call_args_list:
            self.assertEqual(call.kwargs["indices"], self.event_plugin.result_table_id)
            self.assertEqual(call.kwargs["storage_cluster_id"], first_configuration)

    def test_failed_scroll_keeps_sync_progress(self):
        GlobalMetaConfig.set(RISK_SYNC_START_TIME_KEY, 123)
        self.search.return_value = self.response({"event_id": "first"}, total=2, scroll_id="event-cursor")
        self.scroll.side_effect = RuntimeError("scroll failed")

        with (
            mock.patch("services.web.risk.handlers.risk.RISK_SYNC_BATCH_SIZE", 1),
            self.assertRaisesMessage(RuntimeError, "scroll failed"),
        ):
            RiskHandler().load_events(datetime(2026, 6, 19, 10), datetime(2026, 6, 19, 11))

        self.assertEqual(GlobalMetaConfig.get(RISK_SYNC_START_TIME_KEY), 123)

    def test_missing_first_page_cursor_does_not_issue_scroll(self):
        self.search.return_value = self.response({"event_id": "first"}, total=2)

        with self.assertRaises(ApiResultError):
            EventHandler.search_all_event(**self.params(page_size=1))

        self.scroll.assert_not_called()

    def event_list(self, path, *, async_request=False, **overrides):
        match = resolve(path)
        params = {**self.params(), "risk_id": self.risk.risk_id, **overrides}
        headers = {"HTTP_X_ASYNC_TASK": "1"} if async_request else {}
        request = APIRequestFactory().get(path, params, **headers)
        with mock.patch.object(match.func.cls, "get_permissions", return_value=[]):
            return match.func(request, **match.kwargs).render()

    def test_event_list_shares_same_scene_events_but_excludes_other_scenes(self):
        self.risk.scene_id = 1
        self.risk.strategy_rule_id = 11
        self.risk.event_end_time = parse_log_time("2026-06-19 09:00:02")
        self.risk.save(update_fields=["scene_id", "strategy_rule_id", "event_end_time"])
        middle = parse_log_time("2026-06-19 09:00:01")
        other = Risk.objects.create(
            strategy=self.strategy,
            raw_event_id=self.risk.raw_event_id,
            strategy_rule_id=22,
            scene_id=1,
            event_time=middle,
            event_end_time=middle,
        )
        self.doris.return_value = [{"list": []}, {"list": [{"count": 0}]}]
        for scene_id in (1, 2, None):
            with self.subTest(scene_id=scene_id):
                other.scene_id = scene_id
                other.save(update_fields=["scene_id"])
                self.doris.reset_mock()
                self.assertEqual(self.event_list("/api/v1/events/").status_code, 200)
                queries = self.doris.call_args.args[0]
                self.assertEqual(len(queries), 2)
                for query in queries:
                    sql = query["sql"]
                    self.assertNotIn("strategy_rule_id", sql)
                    self.assertEqual("1781830801000" in sql, scene_id != 1)

    def test_event_list_endpoints_keep_business_filters(self):
        for path in ("/api/v1/events/", "/api/v1/event_apigw/", "/api/v1/mcp_user/event/"):
            with self.subTest(path=path):
                self.doris.return_value = [
                    {
                        "list": [
                            {"event_id": "risk-event", "dteventtimestamp": 1781830800000, "event_data": '{"key":1}'}
                        ]
                    },
                    {"list": [{"count": 1}]},
                ]
                response = self.event_list(path, namespace="other", raw_event_id="unrelated", strategy_id="9876")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response.data,
                    {
                        "page": 1,
                        "num_pages": 1,
                        "total": 1,
                        "event_end_time": "2026-06-19 09:00:00",
                        "results": [
                            {
                                "event_id": "risk-event",
                                "dtEventTimeStamp": 1781830800000,
                                "event_time": "2026-06-19 09:00:00",
                                "event_data": {"key": 1},
                            }
                        ],
                    },
                )
                for params in self.doris.call_args.args[0]:
                    sql = params["sql"]
                    self.assertIn("FROM 591_events WHERE", sql)
                    self.assertIn("`raw_event_id`='raw-event'", sql)
                    self.assertIn(f"`strategy_id`={self.strategy.pk}", sql)
                    self.assertIn("`dtEventTimeStamp`>=1781830800000 AND `dtEventTimeStamp`<1781830800001", sql)
        self.search.assert_not_called()

    @mock.patch.object(ListEvent, "apply_async")
    def test_event_list_endpoints_reject_target_fields_before_enqueuing(self, enqueue):
        for path in ("/api/v1/events/", "/api/v1/event_apigw/", "/api/v1/mcp_user/event/"):
            for field in ("index_set_id", "storage_cluster_id"):
                with self.subTest(path=path, field=field):
                    response = self.event_list(path, async_request=True, **{field: ""})
                    self.assertEqual(response.status_code, 400)
        enqueue.assert_not_called()
        self.search.assert_not_called()

    def test_bksec_zero_width_event_time_uses_local_window(self):
        self.doris.return_value = [
            {
                "list": [
                    {"event_id": "b", "dtEventTimeStamp": 1781830800000},
                    {"event_id": "a", "dtEventTimeStamp": 1781830800000},
                ]
            },
            {"list": [{"count": 3}]},
        ]
        events = load_risk_events(self.risk, limit=2)
        self.assertEqual([event["event_id"] for event in events], ["a", "b"])
        sql = self.doris.call_args.args[0][0]["sql"]
        self.assertIn("`dtEventTimeStamp`>=1781830800000 AND `dtEventTimeStamp`<1781830800001", sql)
        self.assertIn("ORDER BY `dtEventTimeStamp` DESC,`event_id` DESC LIMIT 2", sql)
        self.search.assert_not_called()

    def test_fractional_risk_uses_milliseconds_for_all_consumers(self):
        self.risk.event_time = self.risk.event_end_time = parse_log_time("2026-06-19 09:00:00.500")
        self.risk.raw_event_id = r"x\'y"
        self.risk.save()
        self.doris.return_value = [{"list": []}, {"list": [{"count": 0}]}]
        response = self.event_list("/api/v1/events/", start_time="2026-06-19 09:00:00", end_time="2026-06-19 09:00:01")
        self.assertEqual(response.status_code, 200)
        load_risk_events(self.risk)
        self.assertEqual(self.doris.call_count, 2)
        queries = [call.args[0][0]["sql"] for call in self.doris.call_args_list]
        queries.append(RiskEventAggregateSqlBuilder(self.risk).build_count_sql())
        for sql in queries:
            self.assertIn("`dtEventTimeStamp`>=1781830800500", sql)
            self.assertIn("`dtEventTimeStamp`<1781830800501", sql)
            self.assertIn(r"`raw_event_id`='x\\''y'", sql)

    def test_bksec_latest_respects_same_millisecond_tie_breaker_and_display_time(self):
        self.doris.return_value = [
            {"list": [{"event_id": key, "dtEventTimeStamp": 1781830800000} for key in ("b", "a")]},
            {"list": [{"count": 2}]},
        ]
        events = load_risk_events(self.risk, limit=2)
        self.assertEqual(
            render_value("{{ event.event_id }} {{ event.event_time }}", {"event": EventNamespace(events)}),
            "b 2026-06-19 09:00:00",
        )

    def test_open_ended_risk_includes_current_millisecond(self):
        self.risk.event_end_time = None
        self.risk.save()
        self.doris.return_value = [{"list": []}, {"list": [{"count": 0}]}]
        response = self.event_list("/api/v1/events/", end_time="2026-06-26 00:00:00")
        self.assertEqual(response.status_code, 200)
        for sql in (self.doris.call_args.args[0][0]["sql"], RiskEventAggregateSqlBuilder(self.risk).build_count_sql()):
            self.assertIn("`dtEventTimeStamp`<1782273600001", sql)

    def test_manual_event_sync_uses_configured_doris_table(self):
        event = ManualEvent.objects.create(
            raw_event_id="manual-event", strategy=self.strategy, event_time=self.risk.event_time
        )
        row = {
            "manual_event_id": event.pk,
            "strategy_id": event.strategy_id,
            "raw_event_id": event.raw_event_id,
            "event_ms": int(event.event_time.timestamp() * 1000),
        }
        with mock.patch("services.web.bkbase.query.query_sync", return_value={"list": [row]}) as query:
            _sync_manual_event_status()
        event.refresh_from_db()
        self.assertTrue(event.manual_synced)
        self.search.assert_not_called()
        self.assertIn("FROM 591_events", query.call_args.kwargs["sql"])
        self.assertEqual(query.call_args.kwargs["prefer_storage"], "doris")

    @override_settings(DEFAULT_NAMESPACE="space_a")
    def test_update_or_create_rt_uses_only_event_plugin_from_current_space(self):
        plugins = [
            SimpleNamespace(namespace="space_a", bkdata_biz_id=7, collector_plugin_name_en="events_a"),
            SimpleNamespace(namespace="space_b", bkdata_biz_id=8, collector_plugin_name_en="events_b"),
        ]

        def filter_plugins(**kwargs):
            selected = next((plugin for plugin in plugins if plugin.namespace == kwargs["namespace"]), None)
            return SimpleNamespace(first=lambda: selected)

        handler = SimpleNamespace(update_result_table=mock.Mock())
        with mock.patch("services.web.risk.handlers.event.CollectorPlugin.objects.filter", side_effect=filter_plugins):
            EventHandler.update_or_create_rt.__wrapped__(handler)

        handler.update_result_table.assert_called_once_with(plugins[0])

    @override_settings(DEFAULT_NAMESPACE="space_a")
    def test_get_table_id_uses_only_event_plugin_from_current_space(self):
        plugins = [
            SimpleNamespace(namespace="space_a", bkdata_biz_id=7, collector_plugin_name_en="events_a"),
            SimpleNamespace(namespace="space_b", bkdata_biz_id=8, collector_plugin_name_en="events_b"),
        ]

        def filter_plugins(**kwargs):
            selected = next((plugin for plugin in plugins if plugin.namespace == kwargs["namespace"]), None)
            return SimpleNamespace(first=lambda: selected)

        with mock.patch("services.web.risk.handlers.event.CollectorPlugin.objects.filter", side_effect=filter_plugins):
            result = EventHandler.get_table_id()

        self.assertEqual(result, "7_bklog.events_a")
