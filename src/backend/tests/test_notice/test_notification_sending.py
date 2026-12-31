# -*- coding: utf-8 -*-
import datetime
import json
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
    report_notice_send_failed_event,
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

    def test_partial_failure_response_records_failed_receivers(self):
        payload = {"data": {"summary": {"failed": 1}, "failed": ["bob"]}}
        with mock.patch("apps.notice.channel_senders.api.bk_cmsi.send_rtx", return_value=payload):
            result = send_channel_batch("rtx", ["alice", "bob"], "title", "body")
        self.assertFalse(result.success)
        self.assertTrue(result.retryable)
        self.assertEqual(result.failed_receivers, ["bob"])
        self.assertIn("bob", result.error)
        self.assertEqual(result.debug_info[1]["error_type"], "PartialSendFailure")
        self.assertEqual(result.debug_info[1]["failed_receivers"], ["bob"])

    def test_mail_summary_only_failure_is_not_recorded_as_success(self):
        payload = {"data": {"summary": {"failed": 1}, "failed": []}}
        with mock.patch("apps.notice.channel_senders.api.bk_cmsi.send_mail", return_value=payload):
            result = send_channel_batch("mail", ["alice"], "title", "body")
        self.assertFalse(result.success)
        self.assertFalse(result.retryable)
        self.assertEqual(result.failed_receivers, [])
        self.assertIn("failed=1", result.error)

    def test_mail_splits_internal_external_and_respects_switch(self):
        with (
            mock.patch("apps.notice.channel_senders.api.bk_cmsi.send_mail", return_value={"result": True}) as internal,
            mock.patch("apps.notice.channel_senders.api.bk_tof.send_mail", return_value={"result": True}) as external,
            mock.patch("apps.notice.channel_senders.is_external_email_enabled", return_value=True),
        ):
            result = send_channel_batch("mail", ["alice", "user@example.com"], "title", "<p>body</p>")
        self.assertTrue(result.success)
        internal.assert_called_once_with(receiver__username=["alice"], title="title", content="<p>body</p>")
        kwargs = external.call_args.kwargs
        self.assertEqual(kwargs["send_way"], "tof4")
        self.assertEqual(kwargs["receiver"], ["user@example.com"])
        self.assertEqual(kwargs["email_type"], "SEND_TO_INTERNET")
        self.assertEqual(kwargs["body_format"], "Html")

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

    def test_mail_mixed_final_and_retryable_failures_keep_both_parts(self):
        with mock.patch(
            "apps.notice.channel_senders.api.bk_cmsi.send_mail", side_effect=ValueError("bad internal")
        ), mock.patch(
            "apps.notice.channel_senders.api.bk_tof.send_mail", side_effect=TimeoutError("tof timeout")
        ), mock.patch(
            "apps.notice.channel_senders.is_external_email_enabled", return_value=True
        ):
            result = send_channel_batch("mail", ["alice", "user@example.com"], "title", "body")
        self.assertFalse(result.success)
        self.assertTrue(result.retryable)
        self.assertEqual(result.failed_receivers, ["user@example.com"])
        self.assertEqual(result.final_failed_receivers, ["alice"])
        self.assertIn("bad internal", result.final_error)
        self.assertTrue(any(item.get("error_type") == "FinalPartialFailure" for item in result.debug_info))

    def test_wecom_group_registers_once_sends_markdown_and_limits_bytes(self):
        target = {"group_id": 1, "chat_id": "chat-1", "bot_key": "robot-key"}
        with (
            mock.patch("apps.notice.channel_senders.is_wecom_group_enabled", return_value=True),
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

    _NO_FRESH = object()

    def _batch_logs(self, log, fresh=_NO_FRESH):
        fake_qs = mock.MagicMock()
        fake_qs.exclude.return_value.order_by.return_value = [log]
        # 抢占成功后 process_notice_batch 会按 id 重读最新行；默认返回同一对象（无并发变更），
        # 传 _NO_FRESH 模拟重读时行已被其他任务结算（first 返回 None）
        fake_qs.first.return_value = log if fresh is self._NO_FRESH else fresh
        return mock.patch("apps.notice.send_service.NoticeLogV2.objects.filter", return_value=fake_qs)

    def test_send_notice_log_renders_and_test_row_uses_stored_content(self):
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
        self.assertEqual((title, body), ("主题 示例风险标题", "正文 示例风险标题"))
        send.assert_called_once_with("rtx", ["alice"], "主题 示例风险标题", "正文 示例风险标题")

        test_log = self._fake_log(is_test=True, title="测试标题", content="测试正文")
        with mock.patch("apps.notice.send_service.send_channel_batch", return_value=ChannelSendResult()) as send:
            result, title, body = send_notice_log(test_log)
        self.assertTrue(result.success)
        self.assertEqual((title, body), ("测试标题", "测试正文"))
        send.assert_called_once_with("rtx", ["alice"], "测试标题", "测试正文")

    def test_process_batch_retry_and_success(self):
        log = self._fake_log()
        with self._batch_logs(log), mock.patch(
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
        ), mock.patch("apps.notice.send_service._try_claim_notice_log", return_value=True):
            with self.assertRaises(RetryableNoticeBatchError):
                process_notice_batch([1], retry_attempt=0, max_retries=3)
        self.assertEqual(log.receivers, ["bob"])
        self.assertIsNone(log.schedule_at)

        log = self._fake_log()
        with self._batch_logs(log), mock.patch(
            "apps.notice.send_service.send_notice_log",
            return_value=(ChannelSendResult(success=True, debug_info=[{"ok": True}]), "t", "c"),
        ), mock.patch("apps.notice.send_service._delete_bucket") as delete_bucket, mock.patch(
            "apps.notice.send_service._try_claim_notice_log", return_value=True
        ):
            result = process_notice_batch([1], bucket_id=88)
        self.assertTrue(result[0]["success"])
        self.assertTrue(log.schedule_result)
        self.assertIsNotNone(log.schedule_at)
        delete_bucket.assert_called_once_with(88)

    def test_process_batch_uses_fresh_receivers_after_claim(self):
        # 抢占竞态：补偿任务先加载 [A,B]；正常任务已把 A 发送成功并 mark_notice_retry
        # 把 DB 行收窄为 [B] 后释放抢占。补偿任务抢占成功，必须用重读到的 [B] 发送，A 不得重复收。
        stale = self._fake_log(receivers=["alice", "bob"])
        fresh = self._fake_log(receivers=["bob"])
        with self._batch_logs(stale, fresh=fresh), mock.patch(
            "apps.notice.send_service.send_notice_log",
            return_value=(ChannelSendResult(success=True, debug_info=[{"ok": True}]), "t", "c"),
        ) as send_log, mock.patch("apps.notice.send_service._try_claim_notice_log", return_value=True):
            result = process_notice_batch([1])
        self.assertTrue(result[0]["success"])
        # 发送使用重读后的新行，且成功状态回写在新行上
        self.assertIs(send_log.call_args.args[0], fresh)
        self.assertIsNone(stale.schedule_at)
        self.assertIsNotNone(fresh.schedule_at)
        self.assertTrue(fresh.schedule_result)

    def test_process_batch_skips_log_settled_before_reread(self):
        # 抢占成功前该行已被其他任务结算（schedule_at 已写）：重读不到待发行则跳过，不重复发送
        stale = self._fake_log(receivers=["alice", "bob"])
        with self._batch_logs(stale, fresh=None), mock.patch(
            "apps.notice.send_service.send_notice_log"
        ) as send_log, mock.patch("apps.notice.send_service._try_claim_notice_log", return_value=True):
            result = process_notice_batch([1])
        self.assertEqual(result, [])
        send_log.assert_not_called()

    def test_process_batch_final_failure_reports_event_and_marks_bucket_failed(self):
        log = self._fake_log()
        with self._batch_logs(log), mock.patch(
            "apps.notice.send_service.send_notice_log",
            return_value=(ChannelSendResult(success=False, retryable=True, error="still failing"), "t", "c"),
        ), mock.patch("apps.notice.send_service.report_notice_send_failed_event") as report, mock.patch(
            "apps.notice.send_service._mark_bucket_failed"
        ) as mark_failed, mock.patch(
            "apps.notice.send_service._try_claim_notice_log", return_value=True
        ):
            result = process_notice_batch([1], retry_attempt=3, max_retries=3, bucket_id=88)
        self.assertFalse(result[0]["success"])
        self.assertFalse(log.schedule_result)
        report.assert_called_once()
        mark_failed.assert_called_once_with(88)

    def test_process_batch_keeps_previous_final_failure_after_retry_success(self):
        marker = [
            {
                "error": "bad internal",
                "error_type": "FinalPartialFailure",
                "failed_receivers": ["alice"],
            }
        ]
        log = self._fake_log(debug_info=json.dumps(marker, ensure_ascii=False))
        with self._batch_logs(log), mock.patch(
            "apps.notice.send_service.send_notice_log",
            return_value=(ChannelSendResult(success=True, debug_info=[{"ok": True}]), "t", "c"),
        ), mock.patch("apps.notice.send_service.report_notice_send_failed_event") as report, mock.patch(
            "apps.notice.send_service._try_claim_notice_log", return_value=True
        ):
            result = process_notice_batch([1], retry_attempt=1, max_retries=3)
        self.assertFalse(result[0]["success"])
        self.assertFalse(log.schedule_result)
        report.assert_called_once()

    def test_failure_event_skips_test_rows_and_reports_formal_rows(self):
        result = ChannelSendResult(success=False, error="failed", debug_info=[{"error_type": "TimeoutError"}])
        with mock.patch("apps.notice.send_service.NoticeSendFailedEvent") as event_cls:
            report_notice_send_failed_event(self._fake_log(is_test=True), result)
        event_cls.assert_not_called()

        event_instance = mock.Mock()
        with mock.patch("apps.notice.send_service.NoticeSendFailedEvent", return_value=event_instance) as event_cls:
            report_notice_send_failed_event(self._fake_log(), result)
        kwargs = event_cls.call_args.kwargs
        self.assertEqual(kwargs["target"], "risk-1")
        self.assertEqual(kwargs["context"]["event_type"], "risk_process")
        self.assertEqual(kwargs["context"]["channel"], "rtx")
        self.assertEqual(kwargs["context"]["error_type"], "TimeoutError")
        event_instance.async_report.assert_called_once()

    def test_load_strategy_rule_priority_and_fallback(self):
        dispatch_rule = SimpleNamespace(notice_template_config={"mode": "custom"})
        strategy_rule = SimpleNamespace(notice_template_config={"mode": "default"})
        fake_risk = SimpleNamespace(
            strategy_rule_id=2,
            dispatch_rule_id=1,
            strategy_rule=strategy_rule,
            dispatch_rule=dispatch_rule,
        )
        log = SimpleNamespace(event_type="risk_process", relate_id="risk-1")
        with mock.patch("services.web.risk.models.Risk") as risk_model:
            risk_model.objects.filter.return_value.first.return_value = fake_risk
            self.assertIs(load_strategy_rule(log), dispatch_rule)
            fake_risk.dispatch_rule_id = None
            fake_risk.dispatch_rule = None
            self.assertIs(load_strategy_rule(log), strategy_rule)

    def test_try_claim_success_when_not_claimed(self):
        from apps.notice.send_service import _try_claim_notice_log

        log = self._fake_log()
        fake_qs = SimpleNamespace(
            filter=lambda *a, **kw: fake_qs,
            update=lambda **kw: 1,
        )
        with mock.patch("apps.notice.send_service.NoticeLogV2.objects", new=fake_qs):
            self.assertTrue(_try_claim_notice_log(log, now=datetime.datetime(2024, 1, 1)))

    def test_try_claim_fails_when_already_claimed(self):
        from apps.notice.send_service import _try_claim_notice_log

        log = self._fake_log()
        fake_qs = SimpleNamespace(
            filter=lambda *a, **kw: fake_qs,
            update=lambda **kw: 0,
        )
        with mock.patch("apps.notice.send_service.NoticeLogV2.objects", new=fake_qs):
            self.assertFalse(_try_claim_notice_log(log, now=datetime.datetime(2024, 1, 1)))

    def test_process_batch_skips_unclaimed_log(self):
        # 抢占失败（被其他任务占用）时，该行直接跳过，不发送也不推进状态
        log = self._fake_log()
        with self._batch_logs(log), mock.patch(
            "apps.notice.send_service._try_claim_notice_log", return_value=False
        ), mock.patch("apps.notice.send_service.send_notice_log") as send:
            result = process_notice_batch([1])
        self.assertEqual(result, [])
        send.assert_not_called()


class TestSendResourceTests(SimpleTestCase):
    def test_test_send_rejects_invalid_sample_and_external_email_switch(self):
        with self.assertRaises(ValidationError):
            SendTestPlatformTemplate().request(
                {
                    "template_type": "risk_process",
                    "channel": "rtx",
                    "receivers": [{"type": "user", "value": "alice"}],
                    "sample_type": "risk",
                }
            )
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

    def test_test_send_creates_test_row_and_sends_rendered_template(self):
        fake_log = SimpleNamespace(id=100)
        with mock.patch(
            "apps.notice.resources.preview_platform_template",
            return_value={"title": "主题", "body": "正文"},
        ), mock.patch("apps.notice.resources.NoticeLogV2.objects.create", return_value=fake_log) as create, mock.patch(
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
        self.assertTrue(create.call_args.kwargs["is_test"])
        mark_success.assert_called_once()


class TaskAndConfigTests(SimpleTestCase):
    def test_send_task_forwards_bucket_and_periodic_task_settles(self):
        from apps.notice.tasks import (
            send_notice_batch,
            settle_notice_convergence_buckets,
        )

        with mock.patch("apps.notice.tasks.process_notice_batch", return_value=[]) as process:
            send_notice_batch.run([1], context={"risk": {}}, bucket_id=88)
        kwargs = process.call_args.kwargs
        self.assertEqual(kwargs["log_ids"], [1])
        self.assertEqual(kwargs["context"], {"risk": {}})
        self.assertEqual(kwargs["retry_attempt"], 0)
        self.assertEqual(kwargs["max_retries"], 3)
        self.assertEqual(kwargs["bucket_id"], 88)
        with mock.patch(
            "apps.notice.tasks.settle_due_convergence_buckets",
            return_value={"settled": 1, "recovered": 2},
        ) as settle:
            self.assertEqual(settle_notice_convergence_buckets.run(), {"settled": 1, "recovered": 2})
        settle.assert_called_once()

    def test_send_task_retries_each_log_independently(self):
        from apps.notice.tasks import send_notice_batch

        processed = []

        def fake_process(**kwargs):
            processed.append(kwargs["log_ids"])
            if kwargs["log_ids"] == [1]:
                raise RetryableNoticeBatchError(log_id=1, message="temporary")
            return [{"log_id": 2, "success": True}]

        with mock.patch("apps.notice.tasks.process_notice_batch", side_effect=fake_process), mock.patch.object(
            send_notice_batch, "apply_async"
        ) as apply_async:
            result = send_notice_batch.run([1, 2], context={"risk": {}})
        self.assertEqual(processed, [[1], [2]])
        self.assertEqual(result, [{"log_id": 2, "success": True}])
        apply_async.assert_called_once()
        retry_kwargs = apply_async.call_args.kwargs["kwargs"]
        self.assertEqual(retry_kwargs["log_ids"], [1])
        self.assertEqual(retry_kwargs["retry_attempt"], 1)

    def test_tof_default_url_uses_component_tof_path(self):
        from api.domains import BK_TOF_API_URL

        self.assertTrue(BK_TOF_API_URL.endswith("/component/compapi/tof"))

    def test_recover_stuck_notice_batches_reenqueues_timed_out_normal_logs(self):
        from apps.notice.send_service import recover_stuck_notice_batches

        fake_qs = SimpleNamespace(
            filter=lambda *a, **kw: fake_qs,
            order_by=lambda *a: fake_qs,
            values_list=lambda *a, **k: [11, 22],
        )
        with mock.patch("apps.notice.send_service.NoticeLogV2.objects", new=fake_qs), mock.patch(
            "apps.notice.send_service.timezone.now", return_value=datetime.datetime(2024, 1, 1, 0, 0)
        ), mock.patch("apps.notice.tasks.send_notice_batch.delay", return_value=None) as delay:
            count = recover_stuck_notice_batches()
        self.assertEqual(count, 2)
        delay.assert_called_once_with(log_ids=[11, 22])

    def test_recover_stuck_notice_batches_returns_zero_when_none(self):
        from apps.notice.send_service import recover_stuck_notice_batches

        fake_qs = SimpleNamespace(
            filter=lambda *a, **kw: fake_qs,
            order_by=lambda *a: fake_qs,
            values_list=lambda *a, **k: [],
        )
        with mock.patch("apps.notice.send_service.NoticeLogV2.objects", new=fake_qs), mock.patch(
            "apps.notice.send_service.timezone.now", return_value=datetime.datetime(2024, 1, 1, 0, 0)
        ), mock.patch("apps.notice.tasks.send_notice_batch.delay", return_value=None) as delay:
            count = recover_stuck_notice_batches()
        self.assertEqual(count, 0)
        delay.assert_not_called()
