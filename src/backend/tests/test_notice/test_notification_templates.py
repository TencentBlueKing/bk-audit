# -*- coding: utf-8 -*-
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError as DRFValidationError

from apps.notice.builtin_templates import BUILTIN_TEMPLATES
from apps.notice.constants import ConvergeStatus, TemplateChannel, TemplateType
from apps.notice.resources import (
    ListPlatformTemplates,
    UpdatePlatformTemplate,
    _collect_preview_extra_variables,
)
from apps.notice.serializers import (
    NotificationSettingsRuleSerializer,
    UpdatePlatformTemplateRequestSerializer,
)
from apps.notice.template_engine import (
    TemplateRenderError,
    TemplateValidationError,
    build_deadline_context,
    build_event_context,
    extract_template_variables,
    get_sample_context,
    list_platform_templates,
    preview_platform_template,
    render_template,
    resolve_template,
    save_platform_template,
    validate_template,
)
from apps.notice.template_variables import DEFAULT_SAMPLE_CONTEXT


class TemplateValidationTests(SimpleTestCase):
    def test_builtin_templates_are_valid(self):
        for template_type, channels in BUILTIN_TEMPLATES.items():
            for channel, item in channels.items():
                with self.subTest(template_type=template_type, channel=channel):
                    result = validate_template(template_type, channel, item["title"], item["body"])
                    self.assertEqual(result["errors"], [])

    def test_validation_rejects_invalid_variables_syntax_and_missing_mail_title(self):
        result = validate_template("risk_process", "sms", "", "{{ deadline.limit }} {{ unknown.x }}")
        self.assertTrue(any("deadline.limit" in item for item in result["errors"]))
        self.assertTrue(any("unknown.x" in item for item in result["errors"]))
        result = validate_template("risk_process", "rtx", "", "{{ risk.title")
        self.assertTrue(result["errors"])
        result = validate_template("risk_process", "mail", "", "<p>body</p>")
        self.assertIn("邮件主题不能为空", result["errors"])

        tokens, errors = extract_template_variables("{{ risk.hazard | default('xx') }} {{deadline.limit}}")
        self.assertEqual(errors, [])
        self.assertEqual(tokens, ["risk.hazard", "deadline.limit"])

    def test_event_variables_support_base_subscript_unicode_and_extra_whitelist(self):
        base = validate_template("risk_process", "rtx", "", "{{ event.raw_event_id }} {{ event.strategy_rule_id }}")
        self.assertEqual(base["errors"], [])
        convergence = validate_template("convergence", "rtx", "", "{{ event.username }}")
        self.assertTrue(convergence["errors"])
        without_extra = validate_template("risk_process", "rtx", "", "{{ event_data['username'] }}")
        self.assertTrue(any("event_data['username']" in item for item in without_extra["errors"]))
        with_extra = validate_template(
            "risk_process",
            "rtx",
            "",
            "{{ event_data['username'] }} {{ event.username }} {{ event.用户名 }}",
            {"event.username", "event.用户名"},
        )
        self.assertEqual(with_extra["errors"], [])
        canonical_hyphen = 'event_data["user-name"]'
        hyphen_dot = validate_template("risk_process", "rtx", "", "{{ event.user-name }}", {canonical_hyphen})
        self.assertTrue(hyphen_dot["errors"])
        hyphen_bracket = validate_template(
            "risk_process", "rtx", "", "{{ event_data['user-name'] }}", {canonical_hyphen}
        )
        self.assertEqual(hyphen_bracket["errors"], [])

    def test_mail_sanitization_and_render_escaping(self):
        body = (
            '<script>alert(1)</script><p onclick="x">{{ risk.title }}</p>'
            '<a href="javascript:alert(1)">bad</a><a href="{{ risk.url }}">ok</a>'
        )
        validated = validate_template("risk_process", "mail", "主题 {{ risk.title }}", body)
        self.assertNotIn("<script", validated["body"])
        self.assertNotIn("onclick", validated["body"])
        self.assertNotIn("javascript:", validated["body"])
        self.assertIn("{{ risk.title }}", validated["body"])
        self.assertIn('href="{{ risk.url }}"', validated["body"])

        rendered = render_template(
            "risk_process",
            "mail",
            "标题 {{ risk.title }}",
            "<p>{{ risk.hazard | default('默认危害') }}</p><p>{{ risk.guidance }}</p>",
            {"risk": {"title": "<标题>", "guidance": "<指引>"}},
        )
        self.assertEqual(rendered["title"], "标题 <标题>")
        self.assertIn("默认危害", rendered["body"])
        self.assertIn("&lt;指引&gt;", rendered["body"])
        with self.assertRaises(TemplateRenderError):
            render_template("risk_process", "rtx", "", "{{ risk.title", DEFAULT_SAMPLE_CONTEXT)

    def test_resolve_template_summary_and_strategy_custom(self):
        with mock.patch(
            "apps.notice.template_engine._effective_template",
            return_value=({"title": "", "body": "convergence body"}, "builtin", None),
        ) as effective:
            result = resolve_template(
                event_type="risk_process",
                channel="wecom_group",
                converge_status=ConvergeStatus.SUMMARY.value,
            )
        effective.assert_called_once_with(TemplateType.CONVERGENCE.value, TemplateChannel.RTX.value)
        self.assertEqual(result["source"], "builtin")

        rule = SimpleNamespace(
            notice_template_config={"mode": "custom", "templates": {"rtx": {"title": "", "body": "custom rtx"}}}
        )
        with mock.patch("apps.notice.template_engine._effective_template") as effective:
            result = resolve_template(rule=rule, event_type="risk_process", channel="wecom_group")
        effective.assert_not_called()
        self.assertEqual(result, {"title": "", "body": "custom rtx", "source": "strategy_custom"})

    def test_platform_template_list_save_and_preview(self):
        override = SimpleNamespace(
            template_type="risk_process",
            channel="mail",
            title="override title",
            body="override body",
            updated_by="tester",
            updated_at=None,
        )
        with mock.patch(
            "apps.notice.template_engine.NoticePlatformTemplate.objects.filter",
            return_value=[override],
        ):
            templates = list_platform_templates()
        self.assertEqual(len(templates), 28)
        mail = next(item for item in templates if item["template_type"] == "risk_process" and item["channel"] == "mail")
        self.assertEqual((mail["title"], mail["source"]), ("override title", "platform"))

        created = SimpleNamespace(
            template_type="risk_process",
            channel="mail",
            title="主题",
            body="<p>body</p>",
            updated_by="tester",
            updated_at=None,
        )
        with mock.patch(
            "apps.notice.template_engine._effective_template",
            return_value=({"title": "主题", "body": "<p>body</p>"}, "builtin", None),
        ), mock.patch("apps.notice.template_engine._get_override", return_value=None), mock.patch(
            "apps.notice.template_engine.NoticePlatformTemplate.objects.create", return_value=created
        ) as create_mock:
            saved = save_platform_template("risk_process", "mail", body="<p>body</p>")
        self.assertEqual(saved["source"], "platform")
        create_mock.assert_called_once()

        with mock.patch(
            "apps.notice.template_engine._effective_template",
            return_value=(
                {"title": "主题 {{ risk.title }}", "body": "<p>{{ risk.title }}</p>"},
                "builtin",
                None,
            ),
        ):
            preview = preview_platform_template("risk_process", "mail")
        self.assertEqual(preview["title"], "主题 示例风险标题")
        self.assertEqual(preview["sample_source"], "system")

        with mock.patch(
            "apps.notice.template_engine._effective_template",
            return_value=({"title": "", "body": "{{ event.username }}"}, "builtin", None),
        ), mock.patch(
            "apps.notice.template_engine.get_sample_context",
            return_value={"risk": {}, "event": {"username": "alice"}, "event_data": {"username": "alice"}},
        ) as sample_context:
            preview = preview_platform_template(
                "risk_process",
                "rtx",
                risk_id="risk-1",
                sample_type="default",
                extra_allowed_variables={"event.username"},
            )
        sample_context.assert_called_once_with(sample_type="risk", risk_id="risk-1")
        self.assertEqual(preview["body"], "alice")
        self.assertEqual(preview["sample_source"], "risk")

    def test_template_serializers_and_resources_validate_errors(self):
        serializer = UpdatePlatformTemplateRequestSerializer(
            data={"template_type": "bad", "channel": "rtx", "body": "x"}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("template_type", serializer.errors)
        serializer = NotificationSettingsRuleSerializer(
            data={"name": "rule", "event_types": ["convergence"], "window_minutes": 61, "enabled": True}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("event_types", serializer.errors)
        self.assertIn("window_minutes", serializer.errors)

        with mock.patch(
            "apps.notice.resources.list_platform_templates",
            return_value=[
                {
                    "template_type": "risk_process",
                    "channel": "rtx",
                    "title": "",
                    "body": "body",
                    "source": "builtin",
                    "updated_by": "",
                    "updated_at": None,
                }
            ],
        ):
            self.assertEqual(ListPlatformTemplates().request({})[0]["channel"], "rtx")
        with mock.patch(
            "apps.notice.resources.save_platform_template",
            side_effect=TemplateValidationError(["坏模板"]),
        ):
            with self.assertRaises(DRFValidationError):
                UpdatePlatformTemplate().request({"template_type": "risk_process", "channel": "rtx", "body": "body"})


class TemplateContextTests(SimpleTestCase):
    def test_real_risk_sample_uses_display_values_url_and_confirmers(self):
        fake_risk = SimpleNamespace(
            title="真实风险",
            risk_id="risk-1",
            risk_level="HIGH",
            display_status="await_deal",
            status="await_deal",
            strategy=SimpleNamespace(strategy_name="策略A"),
            scene_id=10,
            current_operator=["alice"],
            operator=["bob"],
            event_time=None,
            event_content="描述",
            risk_hazard="危害",
            risk_guidance="指引",
            confirmer=["carol"],
            risk_label="normal",
            last_operate_time=None,
            rule_id=100,
            rule_version=2,
        )
        fake_rule = SimpleNamespace(name="规则A")
        with mock.patch("services.web.risk.models.Risk") as risk_model, mock.patch(
            "services.web.risk.models.RiskRule"
        ) as rule_model, mock.patch("services.web.scene.models.Scene") as scene_model, mock.patch(
            "apps.meta.utils.saas.get_saas_url", return_value="https://saas.example"
        ):
            risk_model.objects.filter.return_value.first.return_value = fake_risk
            rule_model.objects.filter.return_value.filter.return_value.only.return_value.first.return_value = fake_rule
            scene_model.objects.filter.return_value.values_list.return_value.first.return_value = "真实场景"
            context = get_sample_context("risk", "risk-1")
        self.assertEqual(context["risk"]["level"], "高")
        self.assertEqual(context["risk"]["status"], "待处理")
        self.assertEqual(context["risk"]["risk_label"], "正常")
        self.assertEqual(context["risk"]["scene"], "真实场景")
        self.assertEqual(context["risk"]["url"], "https://saas.example/risk-manage/detail/risk-1")
        self.assertEqual(context["risk"]["confirmers"], "carol")
        self.assertEqual(context["risk"]["rule"], "规则A")

        with mock.patch("services.web.risk.models.Risk") as risk_model:
            risk_model.objects.filter.return_value.first.return_value = None
            with self.assertRaises(TemplateValidationError):
                get_sample_context("risk", "risk-not-found")
            risk_model.objects.filter.side_effect = RuntimeError("db down")
            with self.assertRaises(TemplateValidationError):
                get_sample_context("risk", "risk-1")

        with mock.patch(
            "apps.notice.template_engine._effective_template",
            return_value=({"title": "title", "body": "body"}, "builtin", None),
        ), mock.patch("apps.notice.template_engine.get_sample_context", return_value=DEFAULT_SAMPLE_CONTEXT):
            preview = preview_platform_template("risk_process", "rtx", sample_type="risk", risk_id="risk-1")
        self.assertEqual(preview["sample_source"], "risk")

    def test_event_context_formats_extended_fields_and_avoids_dict_attr_collision(self):
        fake_risk = SimpleNamespace(
            raw_event_id="raw-1",
            operator=["alice"],
            event_time=None,
            event_source="api",
            strategy_id=1,
            strategy_rule_id=2,
            event_content=None,
            event_type=["login"],
            event_data={
                "username": "alice",
                "用户名": "张三",
                "items": "字段-items",
                "tags": ["a", "b"],
                "empty": None,
                "user-name": "hyphen",
            },
            event_evidence='[{"ev": "v1", "nums": [1, 2]}]',
        )
        context = build_event_context(fake_risk)
        self.assertEqual(context["strategy_rule_id"], "2")
        self.assertEqual(context["items"], "字段-items")
        self.assertEqual(context["ev"], "v1")
        self.assertEqual(context["nums"], "1,2")
        self.assertEqual(context["event_data"]["tags"], "a,b")
        self.assertEqual(context["event_data"]["empty"], "")
        rendered = render_template(
            "risk_process",
            "rtx",
            "",
            "{{ event.items }}|{{ event_data['items'] }}|{{ event_data['用户名'] }}"
            "|{{ event_data['tags'] }}|{{ event_data['empty'] }}|{{ event_data['user-name'] }}",
            {"event": context, "event_data": context["event_data"]},
        )
        self.assertEqual(rendered["body"], "字段-items|字段-items|张三|a,b||hyphen")

    def test_preview_and_test_helpers_collect_strategy_event_whitelist(self):
        self.assertEqual(
            _collect_preview_extra_variables({"event_fields": ["username", "用户名", "user-name"]}),
            {"event.username", "event.用户名", 'event_data["user-name"]'},
        )
        fake_risk = SimpleNamespace(
            strategy_id=1,
            event_data={"user-name": "alice", "用户名": "张三"},
            event_evidence='[{"ev": "v1"}]',
        )
        strategy = SimpleNamespace(
            event_data_field_configs=[{"field_name": "username"}, {"field_name": "user-name"}],
            event_evidence_field_configs=[],
        )
        expected = {
            "event.username",
            "event.用户名",
            "event.ev",
            'event_data["user-name"]',
        }
        with mock.patch("services.web.risk.models.Risk") as risk_model, mock.patch(
            "services.web.strategy_v2.models.Strategy"
        ) as strategy_model:
            risk_model.objects.filter.return_value.first.return_value = fake_risk
            strategy_model.objects.filter.return_value.first.return_value = strategy
            self.assertEqual(_collect_preview_extra_variables({"risk_id": "risk-1"}), expected)
            # 风险对应策略已删除/不存在时，不能阻断预览，仍使用风险自身事件字段
            strategy_model.objects.filter.return_value.first.return_value = None
            self.assertEqual(
                _collect_preview_extra_variables({"risk_id": "risk-1"}),
                {"event.用户名", "event.ev", 'event_data["user-name"]'},
            )
        self.assertEqual(_collect_preview_extra_variables({}), set())
        strategy = SimpleNamespace(
            event_data_field_configs=[{"field_name": "username"}],
            event_evidence_field_configs=[{"field_name": "ev"}],
        )
        with mock.patch("services.web.strategy_v2.models.Strategy") as strategy_model:
            strategy_model.objects.filter.return_value.first.return_value = strategy
            self.assertEqual(
                _collect_preview_extra_variables({"strategy_id": 1}),
                {"event.username", "event.ev"},
            )
        with mock.patch(
            "apps.notice.template_engine._effective_template",
            return_value=({"title": "", "body": "{{ event_data['username'] }} {{ event.username }}"}, "builtin", None),
        ), mock.patch(
            "apps.notice.template_engine.get_sample_context",
            return_value={"risk": {}, "event": {"username": "张三"}, "event_data": {"username": "张三"}},
        ):
            # 无上下文时保持严格校验，避免预览通过但保存失败
            with self.assertRaises(TemplateValidationError):
                preview_platform_template("risk_process", "rtx")
            preview = preview_platform_template("risk_process", "rtx", extra_allowed_variables={"event.username"})
        self.assertEqual(preview["body"], "张三 张三")

    def test_deadline_context_failures_are_not_replaced_by_sample(self):
        with mock.patch("services.web.risk.models.RiskDeadlineInstance") as instance_model:
            instance_model.objects.filter.return_value.order_by.return_value.first.return_value = None
            with self.assertRaises(TemplateRenderError):
                build_deadline_context("risk-1")
            instance_model.objects.filter.side_effect = RuntimeError("db down")
            with self.assertRaises(TemplateRenderError):
                build_deadline_context("risk-1")

        with mock.patch(
            "apps.notice.template_engine._effective_template",
            return_value=({"title": "", "body": "{{deadline.limit}}"}, "builtin", None),
        ), mock.patch(
            "apps.notice.template_engine.get_sample_context", return_value=DEFAULT_SAMPLE_CONTEXT
        ), mock.patch(
            "apps.notice.template_engine.build_deadline_context",
            side_effect=TemplateRenderError("风险缺少时限实例: risk-1"),
        ):
            with self.assertRaises(TemplateValidationError):
                preview_platform_template("overdue", "rtx", sample_type="risk", risk_id="risk-1")
