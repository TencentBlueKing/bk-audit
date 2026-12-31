# -*- coding: utf-8 -*-
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase

from apps.notice.event_aggregation import (
    aggregate_context_key,
    extract_event_aggregate_tokens,
    parse_event_aggregate_token,
    rewrite_event_aggregate_expressions,
)
from apps.notice.template_engine import (
    TemplateRenderError,
    TemplateValidationError,
    extract_template_variables,
    preview_platform_template,
    render_template,
    validate_template,
)
from apps.notice.template_variables import (
    DEFAULT_SAMPLE_CONTEXT,
    get_notification_template_variables,
)
from core.sql.constants import FieldType
from services.web.risk.constants import EVENT_QUERY_FAILED
from services.web.strategy_v2.notice_config_validator import (
    NoticeConfigError,
    validate_all_notice_configs,
)


class NoticeEventAggregationTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_parse_and_extract_aggregate_tokens(self):
        self.assertEqual(
            parse_event_aggregate_token("list_distinct(event.username)"), ("list_distinct", "username", "event")
        )
        self.assertEqual(parse_event_aggregate_token("count( event.用户名 )"), ("count", "用户名", "event"))
        self.assertEqual(
            parse_event_aggregate_token("list_distinct(event_data['user-name'])"),
            ("list_distinct", "user-name", "event_data"),
        )
        self.assertEqual(
            parse_event_aggregate_token('list_distinct(event_data["operator"])'),
            ("list_distinct", "operator", "event_data"),
        )
        self.assertIsNone(parse_event_aggregate_token("event.username"))
        self.assertIsNone(parse_event_aggregate_token("count(event.event_data)"))
        tokens, errors = extract_template_variables(
            "{{ list_distinct(event.username) | default('') }} {{ event.username }}"
        )
        self.assertEqual(errors, [])
        self.assertEqual(tokens, ["list_distinct(event.username)", "event.username"])
        self.assertEqual(
            extract_event_aggregate_tokens("{{ count(event.username) }} {{ count(event.username) }}"),
            ["count(event.username)"],
        )

    def test_validation_allows_base_and_whitelisted_aggregates(self):
        base = validate_template("risk_process", "rtx", "", "{{ count(event.raw_event_id) }}")
        self.assertEqual(base["errors"], [])
        without_extra = validate_template("risk_process", "rtx", "", "{{ list_distinct(event.username) }}")
        self.assertTrue(any("list_distinct(event.username)" in item for item in without_extra["errors"]))
        with_extra = validate_template(
            "risk_process",
            "rtx",
            "",
            "{{ list_distinct(event.username) }} {{ count(event.用户名) }}",
            {"event.username", "event.用户名"},
        )
        self.assertEqual(with_extra["errors"], [])
        bracket = validate_template(
            "risk_process",
            "rtx",
            "",
            "{{ list_distinct(event_data['user-name']) }}",
            {'event_data["user-name"]'},
        )
        self.assertEqual(bracket["errors"], [])
        unknown = validate_template("risk_process", "rtx", "", "{{ median(event.username) }}", {"event.username"})
        self.assertTrue(unknown["errors"])
        json_blob = validate_template("risk_process", "rtx", "", "{{ count(event.event_data) }}")
        self.assertTrue(json_blob["errors"])
        convergence = validate_template("convergence", "rtx", "", "{{ count(event.raw_event_id) }}")
        self.assertTrue(convergence["errors"])

    def test_strategy_custom_template_allows_aggregate_event_fields(self):
        templates = {
            "rtx": {
                "title": "",
                "body": "{{ list_distinct(event.username) }} {{ list_distinct(event_data['user-name']) }}",
            },
            "mail": {"title": "{{ risk.title }}", "body": "<p>{{ count(event.username) }}</p>"},
            "sms": {"title": "", "body": "{{ risk.title }}"},
            "voice": {"title": "", "body": "{{ risk.title }}"},
        }
        validate_all_notice_configs(
            [{"notice_template_config": {"mode": "custom", "templates": templates}}],
            [],
            strategy_data={
                "event_data_field_configs": [{"field_name": "username"}, {"field_name": "user-name"}],
                "event_evidence_field_configs": [],
            },
        )
        templates["rtx"]["body"] = "{{ list_distinct(event_data['unknown-field']) }}"
        with self.assertRaises(NoticeConfigError):
            validate_all_notice_configs(
                [{"notice_template_config": {"mode": "custom", "templates": templates}}],
                [],
                strategy_data={
                    "event_data_field_configs": [{"field_name": "username"}],
                    "event_evidence_field_configs": [],
                },
            )

    def test_render_uses_sample_without_risk_and_keeps_snapshot_variables(self):
        rendered = render_template(
            "risk_process",
            "rtx",
            "",
            "{{ event.username }}|{{ list_distinct(event.username) }}|{{ list_distinct(event_data['user-name']) }}",
            {
                "event": {"username": "snapshot-user"},
                "event_data": {"username": "snapshot-user", "user-name": "hyphen"},
            },
        )
        self.assertEqual(rendered["body"], "snapshot-user|alice,bob|alice,bob")

    def _fake_risk(self, **kwargs):
        data = {
            "risk_id": "risk-1",
            "strategy": None,
            "event_data": {},
            "event_evidence": {},
        }
        data.update(kwargs)
        return SimpleNamespace(**data)

    def _mock_risk(self, risk_model, risk=None):
        risk_model.objects.select_related.return_value.filter.return_value.first.return_value = (
            risk or self._fake_risk()
        )

    def test_render_queries_event_provider_when_risk_id_present(self):
        with mock.patch("services.web.risk.models.Risk") as risk_model, mock.patch(
            "services.web.risk.report.providers.EventProvider.get", return_value="alice,carol"
        ) as mocked:
            self._mock_risk(risk_model, self._fake_risk(event_data={"username": "alice", "user-name": "bob"}))
            rendered = render_template(
                "risk_process",
                "rtx",
                "人数 {{ count(event.username) }}",
                "{{ list_distinct(event.username) }} {{ list_distinct(event_data['user-name']) }}",
                {"event": {"username": "snapshot-user"}},
                risk_id="risk-1",
            )
        self.assertEqual(rendered["title"], "人数 alice,carol")
        self.assertEqual(rendered["body"], "alice,carol alice,carol")
        self.assertEqual(mocked.call_count, 3)
        mocked.assert_any_call(function="list_distinct", field_name="user-name")

    def test_render_queries_event_table_column_for_base_fields(self):
        with mock.patch("services.web.risk.models.Risk") as risk_model, mock.patch(
            "services.web.risk.handlers.event_provider_sql.RiskEventAggregateSqlBuilder"
        ) as builder_cls, mock.patch(
            "services.web.bkbase.query.query_sync",
            return_value={"list": [{"operator": "alice,bob"}]},
        ), mock.patch(
            "services.web.risk.report.providers.EventProvider.get"
        ) as event_data_get:
            self._mock_risk(risk_model)
            builder_cls.return_value.build_aggregate_sql.return_value = "SELECT 1"
            rendered = render_template(
                "risk_process",
                "rtx",
                "",
                "{{ list_distinct(event.operator) }}",
                DEFAULT_SAMPLE_CONTEXT,
                risk_id="risk-1",
            )
        self.assertEqual(rendered["body"], "alice,bob")
        event_data_get.assert_not_called()
        field_config = builder_cls.return_value.build_aggregate_sql.call_args[0][0][0]
        self.assertEqual(field_config.raw_name, "operator")
        self.assertEqual(field_config.display_name, "operator")

    def test_render_queries_event_evidence_for_evidence_fields(self):
        strategy = SimpleNamespace(
            event_data_field_configs=[],
            event_evidence_field_configs=[{"field_name": "ev"}],
        )
        with mock.patch("services.web.risk.models.Risk") as risk_model, mock.patch(
            "services.web.risk.handlers.event_provider_sql.RiskEventAggregateSqlBuilder"
        ) as builder_cls, mock.patch(
            "services.web.bkbase.query.query_sync",
            return_value={"list": [{"ev": "v1,v2"}]},
        ), mock.patch(
            "services.web.risk.report.providers.EventProvider.get"
        ) as event_data_get:
            self._mock_risk(risk_model, self._fake_risk(strategy=strategy, event_evidence={"ev": "v1"}))
            builder_cls.return_value.build_aggregate_sql.return_value = "SELECT 1"
            rendered = render_template(
                "risk_process",
                "rtx",
                "",
                "{{ list_distinct(event.ev) }}",
                {"event": {"ev": "v1"}},
                risk_id="risk-1",
            )
        self.assertEqual(rendered["body"], "v1,v2")
        event_data_get.assert_not_called()
        field_config = builder_cls.return_value.build_aggregate_sql.call_args[0][0][0]
        self.assertEqual(field_config.raw_name, "event_evidence")
        self.assertEqual(field_config.keys, ["ev"])

    def test_numeric_evidence_field_uses_configured_type_in_aggregate_sql(self):
        strategy = SimpleNamespace(
            event_data_field_configs=[],
            event_evidence_field_configs=[{"field_name": "amount", "field_type": "long"}],
        )
        with mock.patch("services.web.risk.models.Risk") as risk_model, mock.patch(
            "services.web.risk.handlers.event_provider_sql.RiskEventAggregateSqlBuilder"
        ) as builder_cls, mock.patch(
            "services.web.bkbase.query.query_sync",
            return_value={"list": [{"amount": 10}]},
        ), mock.patch(
            "services.web.risk.report.providers.EventProvider.get"
        ) as event_data_get:
            self._mock_risk(risk_model, self._fake_risk(strategy=strategy, event_evidence={"amount": "10"}))
            builder_cls.return_value.build_aggregate_sql.return_value = "SELECT 1"
            rendered = render_template(
                "risk_process",
                "rtx",
                "",
                "{{ max(event.amount) }}",
                {"event": {"amount": "10"}},
                risk_id="risk-1",
            )
        self.assertEqual(rendered["body"], "10")
        event_data_get.assert_not_called()
        field_config = builder_cls.return_value.build_aggregate_sql.call_args[0][0][0]
        self.assertEqual(field_config.raw_name, "event_evidence")
        self.assertEqual(field_config.field_type, FieldType.LONG)

    def test_bracket_aggregate_keeps_event_data_when_name_collides_with_base_field(self):
        with mock.patch("services.web.risk.models.Risk") as risk_model, mock.patch(
            "services.web.risk.handlers.event_provider_sql.RiskEventAggregateSqlBuilder"
        ) as builder_cls, mock.patch(
            "services.web.bkbase.query.query_sync",
            return_value={"list": [{"operator": "from-event-data"}]},
        ), mock.patch(
            "services.web.risk.report.providers.EventProvider.get"
        ) as event_data_get:
            self._mock_risk(risk_model)
            builder_cls.return_value.build_aggregate_sql.return_value = "SELECT 1"
            rendered = render_template(
                "risk_process",
                "rtx",
                "",
                "{{ list_distinct(event_data['operator']) }}",
                DEFAULT_SAMPLE_CONTEXT,
                risk_id="risk-1",
            )
        self.assertEqual(rendered["body"], "from-event-data")
        event_data_get.assert_not_called()
        field_config = builder_cls.return_value.build_aggregate_sql.call_args[0][0][0]
        self.assertEqual(field_config.raw_name, "event_data")
        self.assertEqual(field_config.keys, ["operator"])

    def test_render_fails_when_event_query_fails(self):
        with mock.patch("services.web.risk.models.Risk") as risk_model, mock.patch(
            "services.web.risk.report.providers.EventProvider.get", return_value=EVENT_QUERY_FAILED
        ):
            self._mock_risk(risk_model, self._fake_risk(event_data={"username": "alice"}))
            with self.assertRaises(TemplateRenderError):
                render_template(
                    "risk_process",
                    "rtx",
                    "",
                    "{{ count(event.username) }}",
                    DEFAULT_SAMPLE_CONTEXT,
                    risk_id="risk-1",
                )

    def test_preview_with_risk_uses_aggregate_result_and_surfaces_query_failure(self):
        with mock.patch(
            "apps.notice.template_engine._effective_template",
            return_value=({"title": "", "body": "{{ list_distinct(event.username) }}"}, "builtin", None),
        ), mock.patch(
            "apps.notice.template_engine.get_sample_context",
            return_value={"risk": {"id": "risk-1"}, "event": {"username": "snapshot-user"}, "event_data": {}},
        ), mock.patch(
            "services.web.risk.models.Risk"
        ) as risk_model, mock.patch(
            "services.web.risk.report.providers.EventProvider.get", return_value="alice,bob"
        ):
            self._mock_risk(risk_model, self._fake_risk(event_data={"username": "alice"}))
            preview = preview_platform_template(
                "risk_process",
                "rtx",
                sample_type="risk",
                risk_id="risk-1",
                extra_allowed_variables={"event.username"},
            )
        self.assertEqual(preview["body"], "alice,bob")

        cache.clear()
        with mock.patch(
            "apps.notice.template_engine._effective_template",
            return_value=({"title": "", "body": "{{ list_distinct(event.username) }}"}, "builtin", None),
        ), mock.patch(
            "apps.notice.template_engine.get_sample_context",
            return_value={"risk": {"id": "risk-1"}, "event": {"username": "snapshot-user"}, "event_data": {}},
        ), mock.patch(
            "services.web.risk.models.Risk"
        ) as risk_model, mock.patch(
            "services.web.risk.report.providers.EventProvider.get", return_value=EVENT_QUERY_FAILED
        ):
            self._mock_risk(risk_model, self._fake_risk(event_data={"username": "alice"}))
            with self.assertRaises(TemplateValidationError):
                preview_platform_template(
                    "risk_process",
                    "rtx",
                    sample_type="risk",
                    risk_id="risk-1",
                    extra_allowed_variables={"event.username"},
                )

    def test_variable_list_includes_aggregate_tokens_for_identifier_and_bracket_fields(self):
        variables = get_notification_template_variables(
            "risk_process",
            event_fields=["username", "user-name"],
        )
        tokens = {item["token"] for item in variables}
        self.assertIn("event.username", tokens)
        self.assertIn("list_distinct(event.username)", tokens)
        self.assertIn("count(event.raw_event_id)", tokens)
        self.assertNotIn("sum(event.raw_event_id)", tokens)
        self.assertIn('list_distinct(event_data["user-name"])', tokens)
        self.assertNotIn("count(event.event_data)", tokens)
        numeric_strategy = SimpleNamespace(
            event_data_field_configs=[{"field_name": "amount", "field_type": "long"}],
            event_evidence_field_configs=[],
        )
        numeric_tokens = {
            item["token"] for item in get_notification_template_variables("risk_process", strategy=numeric_strategy)
        }
        self.assertIn("sum(event.amount)", numeric_tokens)
        self.assertTrue(all(item["group"] == "event" for item in variables if "(" in item["token"]))
        convergence = get_notification_template_variables("convergence", event_fields=["username"])
        self.assertFalse(any("(" in item["token"] for item in convergence))

    def test_variable_list_skips_unsupported_evidence_field_and_keeps_data_source_on_collision(self):
        from apps.notice.event_aggregation import _resolve_event_field_source
        from apps.notice.template_variables import collect_strategy_event_variables

        strategy = SimpleNamespace(
            event_data_field_configs=[{"field_name": "trace-id"}],
            event_evidence_field_configs=[{"field_name": "trace-id"}, {"field_name": "evidence-only"}],
        )
        tokens = {item["token"] for item in get_notification_template_variables("risk_process", strategy=strategy)}
        self.assertIn('first(event_data["trace-id"])', tokens)
        self.assertNotIn('first(event_data["evidence-only"])', tokens)
        self.assertNotIn('event_data["evidence-only"]', tokens)
        allowed = collect_strategy_event_variables(strategy)
        invalid = validate_template(
            "risk_process",
            "rtx",
            "",
            '{{ first(event_data["evidence-only"]) }}',
            extra_allowed_variables=allowed,
        )
        self.assertTrue(invalid["errors"])
        risk = SimpleNamespace(
            strategy=strategy,
            event_data={"trace-id": "data"},
            event_evidence={"trace-id": "evidence"},
        )
        self.assertEqual(_resolve_event_field_source(risk, "trace-id", "event_data"), "event_data")

    def test_rewrite_keeps_filters(self):
        rewritten = rewrite_event_aggregate_expressions("{{ list_distinct(event.username) | default('无') }}")
        expected_key = aggregate_context_key("list_distinct", "username")
        self.assertEqual(rewritten, "{{ notice_agg.%s | default('无') }}" % expected_key)
        bracket = rewrite_event_aggregate_expressions("{{ list_distinct(event_data['user-name']) }}")
        self.assertEqual(
            bracket,
            "{{ notice_agg.%s }}" % aggregate_context_key("list_distinct", "user-name", "event_data"),
        )
        self.assertNotEqual(
            aggregate_context_key("list_distinct", "operator"),
            aggregate_context_key("list_distinct", "operator", "event_data"),
        )

    def test_render_reuses_cached_aggregate_until_event_window_changes(self):
        event_end_time = datetime(2026, 12, 22, 10, 5, 0)
        risk = self._fake_risk(
            event_data={"username": "alice"},
            event_time=datetime(2026, 12, 22, 10, 0, 0),
            event_end_time=event_end_time,
        )
        with mock.patch("services.web.risk.models.Risk") as risk_model, mock.patch(
            "services.web.risk.report.providers.EventProvider.get", return_value="alice,bob"
        ) as mocked:
            self._mock_risk(risk_model, risk)
            first = render_template(
                "risk_process",
                "rtx",
                "",
                "{{ list_distinct(event.username) }}",
                {"event": {"username": "snapshot-user"}},
                risk_id="risk-1",
            )
            second = render_template(
                "risk_process",
                "mail",
                "主题",
                "{{ list_distinct(event.username) }}",
                {"event": {"username": "snapshot-user"}},
                risk_id="risk-1",
            )
            risk.event_end_time = event_end_time + timedelta(minutes=1)
            third = render_template(
                "risk_process",
                "rtx",
                "",
                "{{ list_distinct(event.username) }}",
                {"event": {"username": "snapshot-user"}},
                risk_id="risk-1",
            )
            risk.strategy = SimpleNamespace(updated_at=datetime(2026, 12, 22, 11, 0, 0))
            fourth = render_template(
                "risk_process",
                "rtx",
                "",
                "{{ list_distinct(event.username) }}",
                {"event": {"username": "snapshot-user"}},
                risk_id="risk-1",
            )
        self.assertEqual(first["body"], "alice,bob")
        self.assertEqual(second["body"], "alice,bob")
        self.assertEqual(third["body"], "alice,bob")
        self.assertEqual(fourth["body"], "alice,bob")
        self.assertEqual(mocked.call_count, 3)

    def test_render_queries_multiple_aggregates_concurrently(self):
        barrier = threading.Barrier(2, timeout=2)

        def _fake_get(**kwargs):
            barrier.wait()
            return kwargs["field_name"]

        with mock.patch("services.web.risk.models.Risk") as risk_model, mock.patch(
            "services.web.risk.report.providers.EventProvider.get", side_effect=_fake_get
        ):
            self._mock_risk(risk_model, self._fake_risk(event_data={"username": "alice", "account": "bob"}))
            rendered = render_template(
                "risk_process",
                "rtx",
                "",
                "{{ count(event.username) }} {{ count(event.account) }}",
                {"event": {"username": "snapshot-user", "account": "snapshot-account"}},
                risk_id="risk-1",
            )
        self.assertEqual(rendered["body"], "username account")
