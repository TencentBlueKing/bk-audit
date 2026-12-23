# -*- coding: utf-8 -*-
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError as DRFValidationError

from apps.notice.builtin_templates import BUILTIN_TEMPLATES
from apps.notice.constants import ConvergeStatus, TemplateChannel, TemplateType
from apps.notice.resources import ListPlatformTemplates, UpdatePlatformTemplate
from apps.notice.serializers import (
    NotificationSettingsRuleSerializer,
    UpdatePlatformTemplateRequestSerializer,
)
from apps.notice.template_engine import (
    TemplateRenderError,
    TemplateValidationError,
    build_deadline_context,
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
    def test_all_builtin_templates_are_valid(self):
        for template_type, channels in BUILTIN_TEMPLATES.items():
            for channel, item in channels.items():
                with self.subTest(template_type=template_type, channel=channel):
                    result = validate_template(template_type, channel, item["title"], item["body"])
                    self.assertEqual(result["errors"], [])

    def test_validate_rejects_unknown_or_cross_type_variable(self):
        result = validate_template("risk_process", "sms", "", "{{ risk.confirmers }} {{ unknown.x }}")
        self.assertTrue(any("risk.confirmers" in item for item in result["errors"]))
        self.assertTrue(any("unknown.x" in item for item in result["errors"]))

    def test_validate_rejects_invalid_syntax_and_empty_mail_title(self):
        result = validate_template("risk_process", "rtx", "", "{{ risk.title")
        self.assertTrue(result["errors"])
        result = validate_template("risk_process", "mail", "", "<p>body</p>")
        self.assertIn("邮件主题不能为空", result["errors"])

    def test_mail_html_is_sanitized_but_variables_are_preserved(self):
        body = (
            '<script>alert(1)</script><p onclick="x">{{ risk.title }}</p>'
            '<a href="javascript:alert(1)">bad</a><a href="{{ risk.url }}">ok</a>'
        )
        result = validate_template("risk_process", "mail", "主题 {{ risk.title }}", body)
        self.assertNotIn("<script", result["body"])
        self.assertNotIn("onclick", result["body"])
        self.assertNotIn("javascript:", result["body"])
        self.assertIn("{{ risk.title }}", result["body"])
        self.assertIn('href="{{ risk.url }}"', result["body"])

    def test_render_template_with_default_and_context(self):
        result = render_template(
            "risk_process",
            "mail",
            "标题 {{ risk.title }}",
            "<p>{{ risk.hazard | default('默认危害') }}</p><p>{{ risk.guidance }}</p>",
            {"risk": {"title": "<标题>", "guidance": "<指引>"}},
        )
        self.assertEqual(result["title"], "标题 <标题>")
        self.assertIn("默认危害", result["body"])
        self.assertIn("&lt;指引&gt;", result["body"])

    def test_render_template_invalid_syntax_raises(self):
        with self.assertRaises(TemplateRenderError):
            render_template("risk_process", "rtx", "", "{{ risk.title", DEFAULT_SAMPLE_CONTEXT)

    def test_extract_template_variables_ignores_default_filter_argument(self):
        tokens, errors = extract_template_variables("{{ risk.hazard | default('xx') }} {{deadline.limit}}")
        self.assertEqual(errors, [])
        self.assertEqual(tokens, ["risk.hazard", "deadline.limit"])


class TemplateResolutionTests(SimpleTestCase):
    def test_resolve_template_summary_uses_convergence_and_wecom_group_maps_rtx(self):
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
        self.assertEqual(result["body"], "convergence body")

    def test_resolve_template_strategy_custom_for_risk_process(self):
        rule = SimpleNamespace(
            notice_template_config={
                "mode": "custom",
                "templates": {"rtx": {"title": "", "body": "custom rtx"}},
            }
        )
        with mock.patch("apps.notice.template_engine._effective_template") as effective:
            result = resolve_template(rule=rule, event_type="risk_process", channel="wecom_group")
        effective.assert_not_called()
        self.assertEqual(result, {"title": "", "body": "custom rtx", "source": "strategy_custom"})

    def test_list_platform_templates_merges_override(self):
        override = SimpleNamespace(
            template_type="risk_process",
            channel="mail",
            title="override title",
            body="override body",
            updated_by="tester",
            updated_at=None,
        )
        with mock.patch("apps.notice.template_engine.NoticePlatformTemplate.objects.filter") as filter_mock:
            filter_mock.return_value = [override]
            result = list_platform_templates()
        self.assertEqual(len(result), 28)
        target = next(item for item in result if item["template_type"] == "risk_process" and item["channel"] == "mail")
        self.assertEqual(target["title"], "override title")
        self.assertEqual(target["source"], "platform")

    def test_save_platform_template_validates_and_restores(self):
        with mock.patch(
            "apps.notice.template_engine._effective_template",
            return_value=({"title": "主题", "body": "<p>body</p>"}, "builtin", None),
        ), mock.patch("apps.notice.template_engine._get_override", return_value=None), mock.patch(
            "apps.notice.template_engine.NoticePlatformTemplate.objects.create"
        ) as create_mock:
            created = SimpleNamespace(
                template_type="risk_process",
                channel="mail",
                title="主题",
                body="<p>body</p>",
                updated_by="tester",
                updated_at=None,
            )
            create_mock.return_value = created
            result = save_platform_template("risk_process", "mail", body="<p>body</p>")
        self.assertEqual(result["source"], "platform")
        create_mock.assert_called_once()

    def test_preview_platform_template_returns_rendered_sample(self):
        with mock.patch(
            "apps.notice.template_engine._effective_template",
            return_value=(
                {"title": "主题 {{ risk.title }}", "body": "<p>{{ risk.title }}</p>"},
                "builtin",
                None,
            ),
        ):
            result = preview_platform_template("risk_process", "mail")
        self.assertEqual(result["title"], "主题 示例风险标题")
        self.assertIn("示例风险标题", result["body"])
        self.assertEqual(result["sample_source"], "system")

    def test_invalid_update_platform_template_request_serializer(self):
        serializer = UpdatePlatformTemplateRequestSerializer(
            data={"template_type": "bad", "channel": "rtx", "body": "x"}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("template_type", serializer.errors)

    def test_notification_settings_rule_serializer_rejects_invalid_values(self):
        serializer = NotificationSettingsRuleSerializer(
            data={"name": "rule", "event_types": ["convergence"], "window_minutes": 61, "enabled": True}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("event_types", serializer.errors)
        self.assertIn("window_minutes", serializer.errors)

    def test_list_platform_templates_resource(self):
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
            result = ListPlatformTemplates().request({})
        self.assertEqual(result[0]["channel"], "rtx")

    def test_update_platform_template_resource_validation_error(self):
        with mock.patch(
            "apps.notice.resources.save_platform_template",
            side_effect=TemplateValidationError(["坏模板"]),
        ):
            with self.assertRaises(DRFValidationError):
                UpdatePlatformTemplate().request({"template_type": "risk_process", "channel": "rtx", "body": "body"})


class RiskSampleContextTests(SimpleTestCase):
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

    def test_missing_real_risk_sample_raises_instead_of_fallback(self):
        with mock.patch("services.web.risk.models.Risk") as risk_model:
            risk_model.objects.filter.return_value.first.return_value = None
            with self.assertRaises(TemplateValidationError):
                get_sample_context("risk", "risk-not-found")

    def test_real_risk_sample_query_error_raises_instead_of_fallback(self):
        with mock.patch("services.web.risk.models.Risk") as risk_model:
            risk_model.objects.filter.side_effect = RuntimeError("db down")
            with self.assertRaises(TemplateValidationError):
                get_sample_context("risk", "risk-1")

    def test_preview_sample_source_is_risk_when_real_risk_used(self):
        with mock.patch(
            "apps.notice.template_engine._effective_template",
            return_value=({"title": "title", "body": "body"}, "builtin", None),
        ), mock.patch(
            "apps.notice.template_engine.get_sample_context",
            return_value=DEFAULT_SAMPLE_CONTEXT,
        ):
            result = preview_platform_template("risk_process", "rtx", sample_type="risk", risk_id="risk-1")
        self.assertEqual(result["sample_source"], "risk")


class DeadlineContextTests(SimpleTestCase):
    def test_missing_deadline_instance_raises_instead_of_sample(self):
        with mock.patch("services.web.risk.models.RiskDeadlineInstance") as instance_model:
            instance_model.objects.filter.return_value.order_by.return_value.first.return_value = None
            with self.assertRaises(TemplateRenderError):
                build_deadline_context("risk-1")

    def test_deadline_query_error_raises_instead_of_sample(self):
        with mock.patch("services.web.risk.models.RiskDeadlineInstance") as instance_model:
            instance_model.objects.filter.side_effect = RuntimeError("db down")
            with self.assertRaises(TemplateRenderError):
                build_deadline_context("risk-1")

    def test_preview_overdue_real_risk_requires_deadline_context(self):
        with mock.patch(
            "apps.notice.template_engine._effective_template",
            return_value=(
                {"title": "", "body": "{{deadline.limit}}"},
                "builtin",
                None,
            ),
        ), mock.patch(
            "apps.notice.template_engine.get_sample_context",
            return_value=DEFAULT_SAMPLE_CONTEXT,
        ), mock.patch(
            "apps.notice.template_engine.build_deadline_context",
            side_effect=TemplateRenderError("风险缺少时限实例: risk-1"),
        ):
            with self.assertRaises(TemplateValidationError):
                preview_platform_template("overdue", "rtx", sample_type="risk", risk_id="risk-1")
