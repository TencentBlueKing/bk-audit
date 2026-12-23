# -*- coding: utf-8 -*-
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from apps.notice.channel_senders import ChannelSendResult, send_channel_batch
from apps.notice.resources import SendTestPlatformTemplate
from apps.notice.send_service import (
    RetryableNoticeBatchError,
    load_strategy_rule,
    process_notice_batch,
    send_notice_log,
)
from apps.notice.template_variables import DEFAULT_SAMPLE_CONTEXT


class ChannelSenderTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_rtx_sends_cmsi_payload(self):
        with mock.patch("apps.notice.channel_senders.api.bk_cmsi.send_rtx", return_value={"result": True}) as send:
            result = send_channel_batch("rtx", ["alice", "bob"], "title", "body")
        self.assertTrue(result.success)
        send.assert_called_once_with(title="title", receiver__username=["alice", "bob"], content="body")

    def test_mail_splits_internal_and_external(self):
        with (
            mock.patch("apps.notice.channel_senders.api.bk_cmsi.send_mail", return_value={"result": True}) as internal,
            mock.patch("apps.notice.channel_senders.api.bk_tof.send_mail", return_value={"result": True}) as external,
            mock.patch("apps.notice.channel_senders.is_external_email_enabled", return_value=True),
        ):
            result = send_channel_batch("mail", ["alice", "user@example.com"], "title", "<p>body</p>")
        self.assertTrue(result.success)
        internal.assert_called_once_with(receiver__username=["alice"], title="title", content="<p>body</p>")
        external.assert_called_once()
        kwargs = external.call_args.kwargs
        self.assertEqual(kwargs["send_way"], "tof4")
        self.assertEqual(kwargs["receiver"], ["user@example.com"])
        self.assertEqual(kwargs["email_type"], "SEND_TO_INTERNET")
        self.assertEqual(kwargs["body_format"], "Html")

    def test_external_email_flag_blocks_external_without_blocking_internal(self):
        with (
            mock.patch("apps.notice.channel_senders.api.bk_cmsi.send_mail", return_value={"result": True}) as internal,
            mock.patch("apps.notice.channel_senders.api.bk_tof.send_mail") as external,
            mock.patch("apps.notice.channel_senders.is_external_email_enabled", return_value=False),
        ):
            result = send_channel_batch("mail", ["alice", "user@example.com"], "title", "body")
        internal.assert_called_once()
        external.assert_not_called()
        self.assertFalse(result.success)
        self.assertFalse(result.retryable)
        self.assertEqual(result.failed_receivers, ["user@example.com"])

    def test_wecom_group_registers_once_and_sends_markdown(self):
        target = {"group_id": 1, "chat_id": "chat-1", "bot_key": "enc:robot-key"}
        with (
            mock.patch("apps.notice.channel_senders.is_wecom_group_enabled", return_value=True),
            mock.patch("apps.notice.channel_senders.decrypt_bot_key", return_value="robot-key"),
            mock.patch(
                "apps.notice.channel_senders.api.bk_cmsi.new_wecom_sender", return_value={"result": True}
            ) as register,
            mock.patch(
                "apps.notice.channel_senders.api.bk_cmsi.send_wecom_robot", return_value={"result": True}
            ) as send,
        ):
            first = send_channel_batch("wecom_group", [target], "", "**markdown**")
            second = send_channel_batch("wecom_group", [target], "", "**markdown 2**")
        self.assertTrue(first.success and second.success)
        register.assert_called_once()
        self.assertEqual(send.call_count, 2)
        kwargs = send.call_args.kwargs
        self.assertEqual(kwargs["sender"], "robot-key")
        self.assertEqual(kwargs["group_receiver"], ["chat-1"])
        self.assertEqual(kwargs["type"], "markdown")
        self.assertEqual(kwargs["markdown"], {"content": "**markdown 2**", "at_short_name": False})

    def test_wecom_group_blocks_over_4096_bytes(self):
        target = {"chat_id": "chat-1", "bot_key": "enc:key"}
        result = send_channel_batch("wecom_group", [target], "", "中" * 1367)
        self.assertFalse(result.success)
        self.assertFalse(result.retryable)


class SendServiceTests(SimpleTestCase):
    def _fake_log(self, **overrides):
        defaults = {
            "id": 1,
            "event_type": "risk_process",
            "converge_status": "normal",
            "msg_type": ["rtx"],
            "receivers": ["alice"],
            "original_receivers": ["alice"],
            "title": "",
            "content": None,
            "schedule_at": None,
            "schedule_result": None,
            "debug_info": None,
            "is_test": False,
            "relate_id": "risk-1",
            "save": mock.Mock(),
        }
        defaults.update(overrides)
        return SimpleNamespace(**defaults)

    def test_send_notice_log_renders_and_sends(self):
        log = self._fake_log()
        with mock.patch(
            "apps.notice.send_service.build_notice_context",
            return_value=DEFAULT_SAMPLE_CONTEXT,
        ), mock.patch("apps.notice.send_service.load_strategy_rule", return_value=None), mock.patch(
            "apps.notice.send_service.resolve_template",
            return_value={"title": "主题 {{ risk.title }}", "body": "正文 {{ risk.title }}"},
        ), mock.patch(
            "apps.notice.send_service.send_channel_batch",
            return_value=ChannelSendResult(success=True),
        ) as send:
            result, title, body = send_notice_log(log)
        self.assertTrue(result.success)
        self.assertEqual(title, "主题 示例风险标题")
        self.assertEqual(body, "正文 示例风险标题")
        send.assert_called_once_with("rtx", ["alice"], "主题 示例风险标题", "正文 示例风险标题")

    def test_send_notice_log_test_row_uses_stored_rendered_content(self):
        log = self._fake_log(is_test=True, title="测试标题", content="测试正文")
        with mock.patch("apps.notice.send_service.send_channel_batch", return_value=ChannelSendResult()) as send:
            result, title, body = send_notice_log(log)
        self.assertTrue(result.success)
        self.assertEqual((title, body), ("测试标题", "测试正文"))
        send.assert_called_once_with("rtx", ["alice"], "测试标题", "测试正文")

    def test_process_batch_success_marks_schedule(self):
        log = self._fake_log()
        fake_qs = mock.MagicMock()
        fake_qs.exclude.return_value.order_by.return_value = [log]
        with mock.patch("apps.notice.send_service.NoticeLogV2.objects.filter", return_value=fake_qs), mock.patch(
            "apps.notice.send_service.send_notice_log",
            return_value=(ChannelSendResult(success=True, debug_info=[{"ok": True}]), "t", "c"),
        ):
            result = process_notice_batch([1])
        self.assertEqual(result[0]["success"], True)
        self.assertTrue(log.schedule_result)
        self.assertIsNotNone(log.schedule_at)
        log.save.assert_called_once()

    def test_process_batch_retry_updates_failed_receivers_and_raises(self):
        log = self._fake_log()
        fake_qs = mock.MagicMock()
        fake_qs.exclude.return_value.order_by.return_value = [log]
        with mock.patch("apps.notice.send_service.NoticeLogV2.objects.filter", return_value=fake_qs), mock.patch(
            "apps.notice.send_service.send_notice_log",
            return_value=(
                ChannelSendResult(
                    success=False,
                    retryable=True,
                    failed_receivers=["bob"],
                    debug_info=[{"error": "temporary"}],
                    error="temporary",
                ),
                "t",
                "c",
            ),
        ):
            with self.assertRaises(RetryableNoticeBatchError):
                process_notice_batch([1], retry_attempt=0, max_retries=3)
        self.assertEqual(log.receivers, ["bob"])
        self.assertIsNone(log.schedule_at)

    def test_process_batch_last_retry_marks_failure(self):
        log = self._fake_log()
        fake_qs = mock.MagicMock()
        fake_qs.exclude.return_value.order_by.return_value = [log]
        with mock.patch("apps.notice.send_service.NoticeLogV2.objects.filter", return_value=fake_qs), mock.patch(
            "apps.notice.send_service.send_notice_log",
            return_value=(
                ChannelSendResult(success=False, retryable=True, error="still failing"),
                "t",
                "c",
            ),
        ):
            result = process_notice_batch([1], retry_attempt=3, max_retries=3)
        self.assertFalse(result[0]["success"])
        self.assertFalse(log.schedule_result)
        self.assertIsNotNone(log.schedule_at)


class TestSendResourceTests(SimpleTestCase):
    def test_test_send_rejects_missing_risk_for_risk_sample(self):
        with self.assertRaises(ValidationError):
            SendTestPlatformTemplate().request(
                {
                    "template_type": "risk_process",
                    "channel": "rtx",
                    "receivers": [{"type": "user", "value": "alice"}],
                    "sample_type": "risk",
                }
            )

    def test_test_send_rejects_external_email_when_flag_disabled(self):
        with mock.patch("apps.notice.resources.is_external_email_enabled", return_value=False):
            with self.assertRaises(ValidationError):
                SendTestPlatformTemplate().request(
                    {
                        "template_type": "risk_process",
                        "channel": "mail",
                        "receivers": [{"type": "email", "value": "user@example.com"}],
                        "sample_type": "default",
                    }
                )

    def test_test_send_creates_test_log_and_sends_rendered_template(self):
        fake_log = SimpleNamespace(id=100)
        with mock.patch(
            "apps.notice.resources.preview_platform_template",
            return_value={"title": "主题", "body": "正文"},
        ), mock.patch("apps.notice.resources.NoticeLogV2.objects.create", return_value=fake_log,) as create, mock.patch(
            "apps.notice.resources.send_notice_log",
            return_value=(ChannelSendResult(success=True), "主题", "正文"),
        ), mock.patch(
            "apps.notice.resources.mark_notice_success"
        ) as mark_success:
            result = SendTestPlatformTemplate().request(
                {
                    "template_type": "risk_process",
                    "channel": "rtx",
                    "receivers": [{"type": "user", "value": "alice"}],
                    "sample_type": "default",
                }
            )
        self.assertTrue(result["success"])
        self.assertEqual(result["delivery_id"], 100)
        create.assert_called_once()
        self.assertTrue(create.call_args.kwargs["is_test"])
        mark_success.assert_called_once()


class SendTaskTests(SimpleTestCase):
    def test_send_notice_batch_task_calls_process_with_retry_attempt(self):
        from apps.notice.tasks import send_notice_batch

        with mock.patch("apps.notice.tasks.process_notice_batch", return_value=[]) as process:
            self.assertEqual(send_notice_batch.run([1], context={"risk": {}}), [])
        process.assert_called_once()
        kwargs = process.call_args.kwargs
        self.assertEqual(kwargs["log_ids"], [1])
        self.assertEqual(kwargs["context"], {"risk": {}})
        self.assertEqual(kwargs["retry_attempt"], 0)
        self.assertEqual(kwargs["max_retries"], 3)

    def test_load_strategy_rule_prefers_dispatch_rule_when_both_exist(self):
        dispatch_rule = SimpleNamespace(notice_template_config={"mode": "custom"})
        strategy_rule = SimpleNamespace(notice_template_config={"mode": "default"})
        fake_risk = SimpleNamespace(
            strategy_rule_id=2,
            dispatch_rule_id=1,
            strategy_rule=strategy_rule,
            dispatch_rule=dispatch_rule,
        )
        with mock.patch("services.web.risk.models.Risk") as risk_model:
            risk_model.objects.filter.return_value.first.return_value = fake_risk
            result = load_strategy_rule(SimpleNamespace(event_type="risk_process", relate_id="risk-1"))
        self.assertIs(result, dispatch_rule)

    def test_load_strategy_rule_falls_back_to_strategy_rule_without_dispatch(self):
        strategy_rule = SimpleNamespace(notice_template_config={"mode": "custom"})
        fake_risk = SimpleNamespace(
            strategy_rule_id=2,
            dispatch_rule_id=None,
            strategy_rule=strategy_rule,
            dispatch_rule=None,
        )
        with mock.patch("services.web.risk.models.Risk") as risk_model:
            risk_model.objects.filter.return_value.first.return_value = fake_risk
            result = load_strategy_rule(SimpleNamespace(event_type="risk_process", relate_id="risk-1"))
        self.assertIs(result, strategy_rule)

    def test_tof_default_url_uses_component_tof_path(self):
        from api.domains import BK_TOF_API_URL

        self.assertTrue(BK_TOF_API_URL.endswith("/component/compapi/tof"))
