"""验证统一V3查询入口及调用的业务边界。"""
import json
from unittest import mock

from bk_resource.exceptions import APIRequestError
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from services.web.bkbase import query
from services.web.bkbase.common import get_bkbase_version


class QueryServiceTests(SimpleTestCase):
    @override_settings(BKBASE_API_VERSION="v3")
    def test_v3_delegates_original_query(self):
        with mock.patch(
            "services.web.bkbase.query.api.bk_base.query_sync", return_value={"list": [{"count": 100}]}
        ) as call:
            self.assertEqual(query.query_sync("SELECT COUNT(*)"), {"list": [{"count": 100}]})
            call.assert_called_once_with(sql="SELECT COUNT(*)")

    @override_settings(BKBASE_API_VERSION="v3")
    def test_request_timeout_is_optional_passthrough(self):
        with mock.patch("services.web.bkbase.query.api.bk_base.query_sync", return_value={}) as call:
            query.query_sync("SELECT 1", prefer_storage="doris", request_timeout=2.5)
            call.assert_called_once_with(sql="SELECT 1", prefer_storage="doris", request_timeout=2.5)

    @override_settings(BKBASE_API_VERSION="invalid")
    def test_invalid_version_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            get_bkbase_version()

    @override_settings(BKBASE_API_VERSION="v4")
    def test_bulk_order_and_debug_route(self):
        values = [{"list": [{"tag": "first"}]}, {"list": [{"tag": "second"}]}]
        with mock.patch(
            "services.web.bkbase.query.api.bk_base.debug_query_sync.bulk_request", return_value=values
        ) as call:
            self.assertEqual(query.query_sync_bulk([{"sql": "first"}, {"sql": "second"}], debug=True), values)
            call.assert_called_once_with([{"sql": "first"}, {"sql": "second"}])

    @override_settings(BKBASE_API_VERSION="v4")
    def test_configured_v3_query_failure_propagates(self):
        with mock.patch(
            "services.web.bkbase.query.api.bk_base.query_sync",
            side_effect=RuntimeError("upstream unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "upstream unavailable"):
                query.query_sync("SELECT 1")

    def test_scene_and_batch_observation_are_internal(self):
        requests = [
            {"sql": "SELECT * FROM `events`.doris WHERE `thedate` BETWEEN 1 AND 2", "prefer_storage": "doris"},
            {"sql": "SELECT 'secret FROM fake.es WHERE thedate=1' FROM raw /* JOIN fake.hdfs */"},
        ]
        result = [{"list": [{"token": "secret"}]}, {"list": []}]
        with mock.patch(
            "services.web.bkbase.query.api.bk_base.safe_query_sync.bulk_request", return_value=result
        ) as call, mock.patch.object(query.logger, "info") as info:
            self.assertIs(query.query_sync_bulk(requests, safe=True, scene="logs"), result)
        call.assert_called_once_with(requests)
        info.assert_called_once()
        self.assertNotIn("secret", str(info.call_args))
        event = json.loads(info.call_args.args[-1])
        self.assertEqual(event["scene"], "logs")
        self.assertGreaterEqual(event["took_ms"], 0)
        self.assertEqual(
            event["queries"],
            [
                {"prefer_storage": "doris", "table_suffixes": ["doris"], "has_thedate_pruning": True, "rows": 1},
                {"prefer_storage": None, "table_suffixes": ["bare"], "has_thedate_pruning": False, "rows": 0},
            ],
        )

    def test_query_timeout_is_observed_without_sql_or_exception_message(self):
        with mock.patch(
            "services.web.bkbase.query.api.bk_base.query_sync", side_effect=TimeoutError("secret")
        ) as call, mock.patch.object(query.logger, "info") as info:
            with self.assertRaises(TimeoutError):
                query.query_sync("SELECT * FROM secret.es JOIN t.hdfs", scene="preview")
        call.assert_called_once_with(sql="SELECT * FROM secret.es JOIN t.hdfs")
        info.assert_called_once()
        self.assertNotIn("secret", str(info.call_args))
        event = json.loads(info.call_args.args[-1])
        self.assertEqual(event["error"], "TimeoutError")
        self.assertTrue(event["timeout"])
        self.assertEqual(event["queries"][0]["table_suffixes"], ["es", "hdfs"])
        self.assertIsNone(event["queries"][0]["rows"])

    def test_collect_data_false_skips_request_recording_and_safe_sql_logging(self):
        with mock.patch("services.web.bkbase.query.api.bk_base.query_sync") as resource, mock.patch.object(
            query, "suppress_instrumentation"
        ) as suppress, mock.patch.object(query.logger, "info") as info:
            resource.request.return_value = {"list": []}
            result = query.query_sync("SELECT 'secret'", safe=True, collect_data=False, scene="candidate")
        self.assertEqual(result, {"list": []})
        resource.assert_not_called()
        resource.request.assert_called_once_with({"sql": "SELECT 'secret'"})
        suppress.return_value.__enter__.assert_called_once()
        info.assert_called_once()
        self.assertNotIn("secret", str(info.call_args))

    def test_sdk_timeout_and_gateway_timeout(self):
        wrapped = APIRequestError()
        wrapped.__cause__ = TimeoutError()
        for error in (wrapped, APIRequestError(status_code=504)):
            with self.subTest(error=error), mock.patch(
                "services.web.bkbase.query.api.bk_base.query_sync", side_effect=error
            ), mock.patch.object(query.logger, "info") as info:
                with self.assertRaises(APIRequestError):
                    query.query_sync("SELECT 1")
                self.assertTrue(json.loads(info.call_args.args[-1])["timeout"])
