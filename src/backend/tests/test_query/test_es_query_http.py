"""旧 ES 检索的 HTTP 响应契约。"""

import json
from datetime import datetime
from types import SimpleNamespace
from unittest import mock

from bk_resource import resource
from bk_resource.exceptions import APIRequestError
from blueapps.utils.local import request_local
from django.test import TestCase
from django.urls import resolve
from django.utils import translation
from requests import Request, Response
from requests.exceptions import Timeout
from rest_framework.test import APIRequestFactory, force_authenticate

from api.bk_log.constants import INDEX_SET_ID
from api.bk_log.default import EsQuerySearchResource
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig, System
from apps.meta.permissions import SearchLogPermission
from core.exceptions import PermissionException
from core.log import JsonLogFormatter
from services.web.common.constants import ScopeType
from services.web.databus.collector.check.handlers import ReportCheckHandler
from services.web.databus.constants import DEFAULT_STORAGE_CONFIG_KEY
from services.web.databus.models import CollectorPlugin
from services.web.query.utils.time_range import parse_log_time
from tests.test_query.constants import PLUGIN_DATA


class TestEsQueryHTTP(TestCase):
    base_path = "/api/v1/query/namespaces/test-ns/es_query/"
    request_id = "audit-request-1"
    trace_id = "audit-trace-1"
    config_scope = {"config_level": ConfigLevelChoices.NAMESPACE.value, "instance_key": "test-ns"}

    @classmethod
    def setUpTestData(cls):
        cls.plugin = CollectorPlugin.objects.create(**{**PLUGIN_DATA, "namespace": "test-ns", "retention": 7})
        CollectorPlugin.objects.filter(pk=cls.plugin.pk).update(created_at=parse_log_time("2025-01-01 00:00:00"))
        System.objects.create(system_id="test-system", namespace="test-ns", name="Allowed", instance_id="a")
        System.objects.create(system_id="other-system", namespace="other-ns", name="Other", instance_id="b")
        GlobalMetaConfig.set(INDEX_SET_ID, 17, **cls.config_scope)
        GlobalMetaConfig.set(DEFAULT_STORAGE_CONFIG_KEY, "18", **cls.config_scope)

    upstream_marker = "synthetic-bklog-error"
    detail_marker = "synthetic-bklog-detail"
    public_message = "日志查询失败。请核对查询条件，或提供请求 ID 联系管理员。"

    def setUp(self):
        self.http = self.enterContext(mock.patch("requests.sessions.Session.request"))
        self.permissions = self.enterContext(
            mock.patch.object(
                SearchLogPermission, "get_scope_auth_systems", return_value=["test-system", "other-system"]
            )
        )
        self.enterContext(mock.patch.object(resource.query.search.__class__, "_bk_audit_client"))
        self.enterContext(mock.patch.object(request_local, "request_id", self.request_id, create=True))
        self.enterContext(translation.override("zh-hans"))
        self.enterContext(mock.patch("django.utils.timezone.now", return_value=parse_log_time("2026-01-04 00:00:00")))

    def get(self, action="search", **params):
        path = f"{self.base_path}{action}/"
        match = resolve(path)
        request = APIRequestFactory().get(path, params)
        request.user = SimpleNamespace(username="test-user", is_authenticated=True)
        request.otel_trace_id = self.trace_id
        force_authenticate(request, user=request.user)
        with mock.patch.object(request_local, "request", request, create=True):
            return match.func(request, **match.kwargs).render()

    def search(self, **overrides):
        params = {
            "start_time": "2026-01-01 00:00:00",
            "end_time": "2026-01-02 00:00:00",
            "query_string": "sample",
            "page": 1,
            "page_size": 5,
            "scope_type": ScopeType.CROSS_SYSTEM,
            "bind_system_info": "false",
        }
        return self.get(**(params | overrides))

    def upstream_response(self, payload, status_code=200):
        response = Response()
        response.status_code = status_code
        response.request = Request("POST", "https://bklog.example.invalid/esquery_search/").prepare()
        response.url = response.request.url
        response._content = json.dumps(payload).encode()
        return response

    def assert_controlled_error(self, response):
        self.assertEqual(response.status_code, 500)
        self.assertNotIn(self.upstream_marker.encode(), response.content)
        self.assertNotIn(self.detail_marker.encode(), response.content)
        self.assertNotIn(b"bklog.example.invalid", response.content)
        self.assertEqual(
            json.loads(response.content),
            {
                "result": False,
                "code": 500,
                "message": self.public_message,
                "request_id": self.request_id,
                "trace_id": self.trace_id,
                "data": None,
                "errors": None,
            },
        )

    def test_bklog_business_failure_only_returns_controlled_error(self):
        self.http.return_value = self.upstream_response(
            {
                "result": False,
                "code": 1234,
                "message": self.upstream_marker,
                "data": {"details": [{"message": self.detail_marker}]},
            }
        )
        with self.assertLogs("app", level="ERROR") as errors:
            response = self.search()

        self.assert_controlled_error(response)
        self.http.assert_called_once()
        record = next(record for record in errors.records if self.upstream_marker in record.getMessage())
        log = JsonLogFormatter().json_record(record.getMessage(), {}, record)
        self.assertEqual(log["request_id"], json.loads(response.content)["request_id"])

    def test_bklog_http_failure_only_returns_controlled_error(self):
        self.http.return_value = self.upstream_response(
            {"code": 1234, "message": f"{self.upstream_marker} at https://bklog.example.invalid"}, status_code=502
        )

        self.assert_controlled_error(self.search())
        self.http.assert_called_once()

    def test_bklog_network_failure_only_returns_controlled_error(self):
        self.http.side_effect = Timeout(self.detail_marker)

        self.assert_controlled_error(self.search())
        self.http.assert_called_once()

    def test_search_preserves_query_and_authorized_system_filter(self):
        self.http.return_value = self.upstream_response({"result": True, "code": 0, "data": {"hits": {"total": 0}}})
        self.enterContext(mock.patch.object(resource.query.search.__class__, "parse_data", return_value=[]))

        for query in ("sample", "message:sample*"):
            with self.subTest(query=query):
                response = self.search(query_string=query)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    json.loads(response.content)["data"],
                    {"page": 1, "num_pages": 5, "total": 0, "results": [], "scroll_id": None},
                )
                sent_data = self.http.call_args.kwargs["json"]
                self.assertEqual(sent_data["query_string"], query)
                self.assertEqual(sent_data["index_set_id"], 17)
                self.assertEqual(sent_data["storage_cluster_id"], 18)
                self.assertTrue(sent_data["use_time_range"])
                self.assertEqual(sent_data["start_time"], "2026-01-01 00:00:00")
                self.assertIn(
                    {
                        "field": "system_id",
                        "operator": "is one of",
                        "value": ["test-system"],
                        "condition": "and",
                        "type": "field",
                    },
                    sent_data["filter"],
                )

    def test_reserved_fields_return_400_before_calling_bklog(self):
        for field in ("index_set_id", "storage_cluster_id"):
            with self.subTest(field=field):
                response = self.search(**{field: ""})
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, json.loads(response.content)["errors"])
        self.http.assert_not_called()

    def test_query_namespace_must_match_route(self):
        response = self.search(namespace=["test-ns", "other-ns", "test-ns"])

        self.assertEqual(response.status_code, 400)
        self.assertIn("namespace", json.loads(response.content)["errors"])
        self.http.assert_not_called()

    def test_empty_intersection_returns_empty_page(self):
        self.permissions.return_value = ["other-system"]

        response = self.search()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["data"]["total"], 0)
        self.http.assert_not_called()

    def test_start_is_capped_by_retention_and_creation_time(self):
        self.http.return_value = self.upstream_response({"result": True, "code": 0, "data": {"hits": {}}})
        public_cutoff = "2025-12-28 00:00:00"
        for created_at, expected in (
            ("2025-01-01 00:00:00", public_cutoff),
            ("2025-12-30 00:00:00", "2025-12-30 00:00:00"),
        ):
            with self.subTest(expected=expected):
                CollectorPlugin.objects.filter(pk=self.plugin.pk).update(created_at=parse_log_time(created_at))
                response = self.search(start_time="2025-12-01 00:00:00")
                self.assertEqual(response.status_code, 200)
                sent = self.http.call_args.kwargs["json"]
                self.assertEqual(sent["start_time"], expected)
                self.assertEqual(sent["end_time"], "2026-01-02 00:00:00")

    def test_fractional_start_keeps_hits_in_the_first_second(self):
        hit_time = parse_log_time("2026-01-01 09:00:00.500")

        def search_bklog(*args, json, **kwargs):
            included = parse_log_time(json["start_time"]) <= hit_time < parse_log_time(json["end_time"])
            hits = [{"_source": {"message": "first second"}}] if included else []
            return self.upstream_response(
                {"result": True, "code": 0, "data": {"hits": {"total": len(hits), "hits": hits}}}
            )

        self.http.side_effect = search_bklog

        response = self.search(start_time="2026-01-01 09:00:00.125", end_time="2026-01-01 09:00:01")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["data"]["results"], [{"message": "first second"}])
        self.assertEqual(self.http.call_args.kwargs["json"]["start_time"], "2026-01-01 09:00:00")

    def test_fractional_retention_cutoff_remains_enforced_at_second_precision(self):
        self.http.return_value = self.upstream_response({"result": True, "code": 0, "data": {"hits": {}}})
        with mock.patch("django.utils.timezone.now", return_value=parse_log_time("2026-01-04 00:00:00.250")):
            response = self.search(start_time="2025-12-28 00:00:00.500")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.http.call_args.kwargs["json"]["start_time"], "2025-12-28 00:00:01")

    def test_fully_expired_window_returns_empty_page(self):
        response = self.search(start_time="2025-12-01 00:00:00", end_time="2025-12-27 23:59:59")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["data"]["total"], 0)
        self.http.assert_not_called()

    def test_invalid_or_reversed_window_is_rejected(self):
        for start_time in ("invalid", "2026-01-03 00:00:00"):
            with self.subTest(start_time=start_time):
                self.assertEqual(self.search(start_time=start_time).status_code, 400)
        self.http.assert_not_called()

    def test_missing_or_invalid_target_config_uses_controlled_error(self):
        GlobalMetaConfig.objects.filter(config_key=INDEX_SET_ID, **self.config_scope).delete()

        response = self.search()
        self.assertEqual(response.status_code, 500)
        self.assertNotIn("instance_key", json.loads(response.content)["message"])

        GlobalMetaConfig.set(INDEX_SET_ID, 17, **self.config_scope)
        GlobalMetaConfig.set(DEFAULT_STORAGE_CONFIG_KEY, False, **self.config_scope)
        self.assertEqual(self.search().status_code, 500)
        self.http.assert_not_called()

    def test_collector_check_preserves_aggregation_and_uses_namespace_config(self):
        collectors = [{"key": "collector-1"}]
        data = {"aggregations": {"collectors": {"buckets": collectors}}}
        self.http.return_value = self.upstream_response({"result": True, "code": 0, "data": data})

        handler = ReportCheckHandler(namespace="test-ns", end_time=datetime(2026, 1, 2))
        self.assertEqual(handler.search_es(), collectors)

        sent = self.http.call_args.kwargs["json"]
        self.assertEqual(sent["index_set_id"], 17)
        self.assertEqual(sent["storage_cluster_id"], 18)
        self.assertEqual(sent["aggs"], handler.query_config["aggs"])
        self.assertEqual(sent["time_field"], handler.query_config["time_field"])

    def test_permission_denial_preserves_apply_data(self):
        self.permissions.side_effect = PermissionException(
            action_name="查询日志", permission={"actions": []}, apply_url="https://iam.example.invalid"
        )

        response = self.search()

        self.assertEqual(response.status_code, 403)
        payload = json.loads(response.content)
        self.assertEqual(payload["code"], "9900403")
        self.assertEqual(payload["data"], {"permission": {"actions": []}, "apply_url": "https://iam.example.invalid"})
        self.http.assert_not_called()

    def test_invalid_params_return_validation_error(self):
        response = self.search(page="invalid")

        self.assertEqual(response.status_code, 400)
        self.assertIn("page", json.loads(response.content)["message"].lower())
        self.http.assert_not_called()

    def test_search_does_not_rewrite_errors_from_other_calls(self):
        other_calls = (
            ("permission-service", EsQuerySearchResource.action),
            (EsQuerySearchResource.module_name, "/search_index_set/operators/"),
        )
        for module_name, url in other_calls:
            with self.subTest(module_name=module_name, url=url):
                self.permissions.side_effect = APIRequestError(
                    module_name=module_name, url=url, result="dependency lookup failed"
                )
                self.assertEqual(json.loads(self.search().content)["message"], "dependency lookup failed")
        self.http.assert_not_called()

    def test_other_action_does_not_rewrite_bklog_error(self):
        error = APIRequestError(
            module_name=EsQuerySearchResource.module_name,
            url=EsQuerySearchResource.action,
            result="field map lookup failed",
        )
        with mock.patch.object(resource.query.field_map.__class__, "perform_request", side_effect=error):
            response = self.get("field_map", fields="system_id")

        self.assertEqual(json.loads(response.content)["message"], "field map lookup failed")
        self.http.assert_not_called()
