# -*- coding: utf-8 -*-
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from apps.notice import send_service
from apps.notice.channel_senders import ChannelSendResult
from apps.notice.constants import (
    NOTICE_CONVERGENCE_ITEM_LIMIT,
    NOTICE_CONVERGENCE_LOG_ID_LIMIT,
    ConvergeBucketStatus,
    ConvergeStatus,
)
from apps.notice.send_service import (
    _append_log_to_convergence_bucket,
    _build_convergence_item_list,
    _resolve_bucket_receiver,
    _unique_final_recipients,
    build_convergence_context,
    emit_notice_event,
    process_notice_batch,
    recover_convergence_bucket,
    report_notice_send_failed_event,
    settle_convergence_bucket,
)
from apps.notice.utils import build_dedup_key


class EmitNoticeEventTests(SimpleTestCase):
    def _empty_rule_manager(self):
        manager = mock.MagicMock()
        manager.filter.return_value.order_by.return_value = []
        return manager

    def test_emit_normal_event_keeps_batch_receivers_and_enqueues(self):
        created = SimpleNamespace(id=11)
        log_manager = mock.MagicMock()
        log_manager.filter.return_value.first.return_value = None
        log_manager.create.return_value = created
        with (
            mock.patch("apps.notice.send_service.NoticeConvergenceRule.objects", self._empty_rule_manager()),
            mock.patch("apps.notice.send_service.NoticeLogV2.objects", log_manager),
            mock.patch("apps.notice.send_service.transaction.atomic", nullcontext),
            mock.patch("apps.notice.send_service._enqueue_notice_batch") as enqueue,
        ):
            result = emit_notice_event(
                event_type="risk_process",
                risk_id="risk-1",
                scene_id=3,
                cycle_no=2,
                batches=[
                    {
                        "channel": "rtx",
                        "batch_key": "processor",
                        "receivers": ["alice", "bob"],
                        "original_receivers": ["alice", "bob"],
                    }
                ],
            )
        self.assertEqual(result, {"log_ids": [11], "held": False})
        kwargs = log_manager.create.call_args.kwargs
        self.assertEqual(kwargs["receivers"], ["alice", "bob"])
        self.assertEqual(kwargs["msg_type"], ["rtx"])
        self.assertEqual(kwargs["event_type"], "risk_process")
        self.assertEqual(kwargs["converge_status"], ConvergeStatus.NORMAL.value)
        self.assertFalse(kwargs["is_test"])
        self.assertEqual(
            kwargs["dedup_key"],
            build_dedup_key("notice_event", "risk_process", "risk-1", 2, "rtx", "processor", ""),
        )
        enqueue.assert_called_once_with([11])

    def test_emit_converged_event_creates_one_row_and_buckets_per_recipient(self):
        rule = SimpleNamespace(id=9, name="5分钟收敛", window_minutes=5, event_types=["risk_process"], enabled=True)
        rule_manager = mock.MagicMock()
        rule_manager.filter.return_value.order_by.return_value = [rule]
        created = SimpleNamespace(id=12)
        log_manager = mock.MagicMock()
        log_manager.filter.return_value.first.return_value = None
        log_manager.create.return_value = created
        with (
            mock.patch("apps.notice.send_service.NoticeConvergenceRule.objects", rule_manager),
            mock.patch("apps.notice.send_service.NoticeLogV2.objects", log_manager),
            mock.patch("apps.notice.send_service.transaction.atomic", nullcontext),
            mock.patch("apps.notice.send_service._append_log_to_convergence_bucket") as append,
            mock.patch("apps.notice.send_service._enqueue_notice_batch") as enqueue,
        ):
            result = emit_notice_event(
                event_type="risk_process",
                risk_id="risk-1",
                scene_id=3,
                cycle_no=2,
                batches=[
                    {
                        "channel": "mail",
                        "batch_key": "processor",
                        "receivers": ["alice", "bob"],
                        "original_receivers": ["alice", "bob"],
                    }
                ],
            )
        self.assertEqual(result, {"log_ids": [12], "held": True})
        kwargs = log_manager.create.call_args.kwargs
        self.assertEqual(kwargs["receivers"], ["alice", "bob"])
        self.assertEqual(kwargs["converge_status"], ConvergeStatus.HELD.value)
        self.assertEqual(append.call_count, 2)
        recipients = [call.kwargs["final_recipient"] for call in append.call_args_list]
        self.assertEqual(recipients, ["alice", "bob"])
        for call in append.call_args_list:
            self.assertEqual(call.kwargs["log_id"], 12)
            self.assertEqual(call.kwargs["channel"], "mail")
            self.assertEqual(call.kwargs["scene_id"], 3)
        enqueue.assert_not_called()

    def test_emit_duplicate_dedup_returns_existing_without_enqueue(self):
        existing = SimpleNamespace(id=7, converge_status=ConvergeStatus.HELD.value)
        log_manager = mock.MagicMock()
        log_manager.filter.return_value.first.return_value = existing
        with (
            mock.patch("apps.notice.send_service.NoticeConvergenceRule.objects", self._empty_rule_manager()),
            mock.patch("apps.notice.send_service.NoticeLogV2.objects", log_manager),
            mock.patch("apps.notice.send_service.transaction.atomic", nullcontext),
            mock.patch("apps.notice.send_service._enqueue_notice_batch") as enqueue,
        ):
            result = emit_notice_event(
                event_type="risk_process",
                risk_id="risk-1",
                batches=[{"channel": "rtx", "batch_key": "processor", "receivers": ["alice"]}],
            )
        self.assertEqual(result, {"log_ids": [7], "held": True})
        log_manager.create.assert_not_called()
        enqueue.assert_not_called()

    def test_emit_rejects_invalid_args_and_disabled_wecom_group(self):
        with self.assertRaises(ValidationError):
            emit_notice_event(event_type="bad", risk_id="r", batches=[])
        with self.assertRaises(ValidationError):
            emit_notice_event(event_type="risk_process", risk_id="r", batches=[])
        with mock.patch("apps.notice.send_service.is_wecom_group_enabled", return_value=False):
            with self.assertRaises(ValidationError):
                emit_notice_event(
                    event_type="risk_process",
                    risk_id="r",
                    batches=[
                        {
                            "channel": "wecom_group",
                            "batch_key": "processor",
                            "receivers": [{"chat_id": "chat-1", "bot_key": "enc:key"}],
                        }
                    ],
                )


class ConvergenceBucketTests(SimpleTestCase):
    def _bucket(self, **overrides):
        defaults = {
            "id": 1,
            "event_type": "risk_process",
            "final_recipient": "alice",
            "channel": "rtx",
            "scene_id": 3,
            "rule_snapshot": {"rule_id": 9, "name": "5分钟收敛", "window_minutes": 5},
            "notice_log_ids": [],
            "window_start": None,
            "window_end": None,
            "status": ConvergeBucketStatus.ACTIVE.value,
            "active_key": "risk_process:alice:rtx:3",
            "count": 0,
            "save": mock.Mock(),
        }
        defaults.update(overrides)
        return SimpleNamespace(**defaults)

    def _mock_bucket_manager(self, bucket):
        manager = mock.MagicMock()
        lookup = mock.MagicMock()
        lookup.first.return_value = bucket
        manager.select_for_update.return_value.filter.return_value = lookup
        return manager

    def test_append_bucket_uses_same_log_for_each_recipient_and_caps_ids(self):
        bucket = self._bucket(
            notice_log_ids=list(range(1, NOTICE_CONVERGENCE_LOG_ID_LIMIT + 1)),
            count=NOTICE_CONVERGENCE_LOG_ID_LIMIT,
        )
        manager = self._mock_bucket_manager(bucket)
        rule = SimpleNamespace(id=9, name="规则", window_minutes=5)
        with mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects", manager):
            result = _append_log_to_convergence_bucket(
                rule=rule,
                event_type="risk_process",
                final_recipient="alice",
                channel="rtx",
                scene_id=3,
                log_id=999,
                now=SimpleNamespace(isoformat=lambda: "now"),
            )
        self.assertIs(result, bucket)
        self.assertEqual(bucket.count, NOTICE_CONVERGENCE_LOG_ID_LIMIT + 1)
        self.assertEqual(len(bucket.notice_log_ids), NOTICE_CONVERGENCE_LOG_ID_LIMIT)
        bucket.save.assert_called_once()

    def test_append_bucket_does_not_double_count_same_log(self):
        bucket = self._bucket(notice_log_ids=[101], count=1)
        manager = self._mock_bucket_manager(bucket)
        rule = SimpleNamespace(id=9, name="规则", window_minutes=5)
        with mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects", manager):
            _append_log_to_convergence_bucket(
                rule=rule,
                event_type="risk_process",
                final_recipient="alice",
                channel="rtx",
                scene_id=3,
                log_id=101,
                now=SimpleNamespace(isoformat=lambda: "now"),
            )
        self.assertEqual(bucket.count, 1)
        self.assertEqual(bucket.notice_log_ids, [101])
        bucket.save.assert_not_called()

    def test_unique_final_recipients_and_receiver_resolution(self):
        self.assertEqual(
            _unique_final_recipients(
                ["alice", "alice", {"value": "bob"}],
            ),
            ["alice", "bob"],
        )
        group = {"chat_id": "chat-1", "bot_key": "enc:key"}
        source = SimpleNamespace(receivers=[group])
        bucket = self._bucket(channel="wecom_group", final_recipient="chat-1")
        self.assertEqual(_resolve_bucket_receiver(bucket, [source]), group)
        personal_bucket = self._bucket(channel="rtx", final_recipient="alice")
        self.assertEqual(_resolve_bucket_receiver(personal_bucket, [source]), "alice")

    def test_build_convergence_context_and_item_list_truncation(self):
        bucket = self._bucket(count=25)
        sources = [SimpleNamespace(id=index) for index in range(25)]
        with (
            mock.patch(
                "apps.notice.send_service._summary_source_title",
                side_effect=lambda log: f"标题{log.id}",
            ),
            mock.patch("apps.notice.send_service._scene_name", return_value="示例场景"),
            mock.patch("apps.notice.send_service._convergence_url", return_value="https://audit.example.com"),
            mock.patch("apps.notice.send_service._format_local_datetime", side_effect=lambda value: "时间"),
        ):
            context = build_convergence_context(bucket, sources)
        convergence = context["convergence"]
        self.assertEqual(convergence["window"], "5分钟")
        self.assertEqual(convergence["count"], "25")
        self.assertEqual(convergence["scene"], "示例场景")
        self.assertEqual(convergence["rule_name"], "5分钟收敛")
        self.assertEqual(convergence["url"], "https://audit.example.com")
        self.assertEqual(convergence["item_list"].count("；"), NOTICE_CONVERGENCE_ITEM_LIMIT)
        self.assertTrue(convergence["item_list"].endswith("等共25条"))

    def test_item_list_limits_total_length(self):
        bucket = self._bucket(count=20)
        sources = [SimpleNamespace(id=index) for index in range(20)]
        with mock.patch("apps.notice.send_service._summary_source_title", return_value="很长的标题" * 50):
            item_list = _build_convergence_item_list(bucket, sources)
        self.assertLessEqual(len(item_list), 500)
        self.assertTrue(item_list.endswith("等共20条"))


class ConvergenceSettlementTests(SimpleTestCase):
    def _bucket(self, **overrides):
        defaults = {
            "id": 1,
            "event_type": "risk_process",
            "final_recipient": "alice",
            "channel": "rtx",
            "scene_id": 3,
            "rule_snapshot": {"name": "5分钟收敛", "window_minutes": 5},
            "notice_log_ids": [101, 102],
            "window_start": None,
            "window_end": None,
            "status": ConvergeBucketStatus.ACTIVE.value,
            "active_key": "risk_process:alice:rtx:3",
            "count": 2,
        }
        defaults.update(overrides)
        return SimpleNamespace(**defaults)

    def test_settle_bucket_claimed_dispatches_output(self):
        bucket = self._bucket()
        manager = mock.MagicMock()
        manager.filter.return_value.update.return_value = 1
        filter_after = mock.MagicMock()
        filter_after.first.return_value = bucket
        manager.filter.side_effect = [manager.filter.return_value, filter_after]
        with (
            mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects", manager),
            mock.patch("apps.notice.send_service._bucket_source_logs", return_value=[SimpleNamespace(id=101)]),
            mock.patch("apps.notice.send_service._dispatch_bucket_output", return_value=201) as dispatch,
        ):
            result = settle_convergence_bucket(1)
        self.assertEqual(result, 201)
        manager.filter.return_value.update.assert_called_once()
        dispatch.assert_called_once()

    def test_settle_bucket_claim_failure_skips(self):
        manager = mock.MagicMock()
        manager.filter.return_value.update.return_value = 0
        with mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects", manager):
            self.assertIsNone(settle_convergence_bucket(1))

    def test_settle_bucket_marks_failed_on_dispatch_exception(self):
        bucket = self._bucket()
        manager = mock.MagicMock()
        filter_after = mock.MagicMock()
        filter_after.first.return_value = bucket
        manager.filter.side_effect = [manager.filter.return_value, filter_after]
        manager.filter.return_value.update.return_value = 1
        with (
            mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects", manager),
            mock.patch("apps.notice.send_service._bucket_source_logs", return_value=[SimpleNamespace(id=101)]),
            mock.patch("apps.notice.send_service._dispatch_bucket_output", side_effect=RuntimeError("boom")),
            mock.patch("apps.notice.send_service._mark_bucket_failed") as mark_failed,
        ):
            self.assertIsNone(settle_convergence_bucket(1))
        mark_failed.assert_called_once_with(1)

    def test_recover_bucket_reuses_existing_output(self):
        bucket = self._bucket(status=ConvergeBucketStatus.SENDING.value)
        source_logs = [SimpleNamespace(id=101)]
        output = SimpleNamespace(id=301, schedule_result=None, schedule_at=None)
        with (
            mock.patch("apps.notice.send_service._bucket_source_logs", return_value=source_logs),
            mock.patch("apps.notice.send_service._find_bucket_output_log", return_value=output),
            mock.patch("apps.notice.send_service.build_convergence_context", return_value={"convergence": {}}),
            mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects") as bucket_manager,
            mock.patch("apps.notice.send_service._enqueue_notice_batch") as enqueue,
        ):
            result = recover_convergence_bucket(bucket)
        self.assertEqual(result, 301)
        bucket_manager.filter.return_value.update.assert_called_once()
        enqueue.assert_called_once()
        args, kwargs = enqueue.call_args
        self.assertEqual(args[0], [301])
        self.assertEqual(kwargs["bucket_id"], 1)
        self.assertIsNotNone(kwargs["context"])


class NoticeFailureAlertTests(SimpleTestCase):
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

    def test_report_event_skips_test_send(self):
        log = self._fake_log(is_test=True)
        result = ChannelSendResult(success=False, error="failed")
        with mock.patch("apps.notice.send_service.NoticeSendFailedEvent") as event_cls:
            report_notice_send_failed_event(log, result)
        event_cls.assert_not_called()

    def test_report_event_async_reports_formal_failure(self):
        log = self._fake_log()
        result = ChannelSendResult(
            success=False,
            error="failed",
            debug_info=[{"error_type": "TimeoutError"}],
        )
        event_instance = mock.Mock()
        with mock.patch("apps.notice.send_service.NoticeSendFailedEvent", return_value=event_instance) as event_cls:
            report_notice_send_failed_event(log, result)
        event_cls.assert_called_once()
        kwargs = event_cls.call_args.kwargs
        self.assertEqual(kwargs["target"], "risk-1")
        self.assertEqual(kwargs["context"]["event_type"], "risk_process")
        self.assertEqual(kwargs["context"]["channel"], "rtx")
        self.assertEqual(kwargs["context"]["error_type"], "TimeoutError")
        event_instance.async_report.assert_called_once()

    def test_process_batch_final_failure_reports_event_and_marks_bucket_failed(self):
        log = self._fake_log()
        fake_qs = mock.MagicMock()
        fake_qs.exclude.return_value.order_by.return_value = [log]
        with (
            mock.patch("apps.notice.send_service.NoticeLogV2.objects.filter", return_value=fake_qs),
            mock.patch(
                "apps.notice.send_service.send_notice_log",
                return_value=(ChannelSendResult(success=False, retryable=True, error="still failing"), "t", "c"),
            ),
            mock.patch("apps.notice.send_service.report_notice_send_failed_event") as report,
            mock.patch("apps.notice.send_service._mark_bucket_failed") as mark_failed,
        ):
            result = process_notice_batch([1], retry_attempt=3, max_retries=3, bucket_id=88)
        self.assertFalse(result[0]["success"])
        report.assert_called_once()
        mark_failed.assert_called_once_with(88)

    def test_process_batch_success_deletes_bucket(self):
        log = self._fake_log()
        fake_qs = mock.MagicMock()
        fake_qs.exclude.return_value.order_by.return_value = [log]
        with (
            mock.patch("apps.notice.send_service.NoticeLogV2.objects.filter", return_value=fake_qs),
            mock.patch(
                "apps.notice.send_service.send_notice_log",
                return_value=(ChannelSendResult(success=True), "t", "c"),
            ),
            mock.patch("apps.notice.send_service._delete_bucket") as delete_bucket,
        ):
            result = process_notice_batch([1], bucket_id=88)
        self.assertTrue(result[0]["success"])
        delete_bucket.assert_called_once_with(88)

    def test_send_task_forwards_bucket_id_and_periodic_task_settles(self):
        from apps.notice.tasks import (
            send_notice_batch,
            settle_notice_convergence_buckets,
        )

        with mock.patch("apps.notice.tasks.process_notice_batch", return_value=[]) as process:
            send_notice_batch.run([1], context={"a": 1}, bucket_id=88)
        kwargs = process.call_args.kwargs
        self.assertEqual(kwargs["bucket_id"], 88)
        with mock.patch(
            "apps.notice.tasks.settle_due_convergence_buckets",
            return_value={"settled": 1, "recovered": 2},
        ) as settle:
            result = settle_notice_convergence_buckets.run()
        self.assertEqual(result, {"settled": 1, "recovered": 2})
        settle.assert_called_once()


class ConvergenceOutputTests(SimpleTestCase):
    def _bucket(self, **overrides):
        defaults = {
            "id": 1,
            "event_type": "risk_process",
            "final_recipient": "alice",
            "channel": "rtx",
            "scene_id": 3,
            "rule_snapshot": {"name": "5分钟收敛", "window_minutes": 5},
            "notice_log_ids": [101, 102],
            "window_start": None,
            "window_end": None,
            "status": ConvergeBucketStatus.SENDING.value,
            "active_key": None,
            "count": 1,
        }
        defaults.update(overrides)
        return SimpleNamespace(**defaults)

    def _source(self, log_id=101, **overrides):
        defaults = {
            "id": log_id,
            "relate_type": "risk",
            "relate_id": "risk-1",
            "agg_key": "processor",
            "msg_type": ["rtx"],
            "receivers": ["alice", "bob"],
            "original_receivers": ["alice", "bob"],
            "title": "",
            "event_type": "risk_process",
            "converge_status": ConvergeStatus.HELD.value,
        }
        defaults.update(overrides)
        return SimpleNamespace(**defaults)

    def test_dispatch_count_one_creates_single_receiver_output_row(self):
        bucket = self._bucket()
        source = self._source()
        output = SimpleNamespace(id=301, schedule_result=None, schedule_at=None)
        log_manager = mock.MagicMock()
        log_manager.filter.return_value.first.return_value = None
        log_manager.create.return_value = output
        bucket_manager = mock.MagicMock()
        with (
            mock.patch("apps.notice.send_service.NoticeLogV2.objects", log_manager),
            mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects", bucket_manager),
            mock.patch("apps.notice.send_service.transaction.atomic", nullcontext),
            mock.patch("apps.notice.send_service._enqueue_notice_batch") as enqueue,
        ):
            result = send_service._dispatch_bucket_output(bucket, [source])
        self.assertEqual(result, 301)
        kwargs = log_manager.create.call_args.kwargs
        self.assertEqual(kwargs["receivers"], ["alice"])
        self.assertEqual(kwargs["msg_type"], ["rtx"])
        self.assertEqual(kwargs["event_type"], "risk_process")
        self.assertEqual(kwargs["converge_status"], ConvergeStatus.NORMAL.value)
        self.assertEqual(kwargs["relate_id"], "risk-1")
        enqueue.assert_called_once_with([301], context=None, bucket_id=1)

    def test_dispatch_summary_passes_convergence_context(self):
        bucket = self._bucket(count=2)
        source = self._source()
        output = SimpleNamespace(id=302, schedule_result=None, schedule_at=None)
        context = {"convergence": {"count": "2"}}
        with (
            mock.patch("apps.notice.send_service._find_bucket_output_log", return_value=output),
            mock.patch("apps.notice.send_service.build_convergence_context", return_value=context) as build_context,
            mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects") as bucket_manager,
            mock.patch("apps.notice.send_service._enqueue_notice_batch") as enqueue,
        ):
            result = send_service._dispatch_bucket_output(bucket, [source])
        self.assertEqual(result, 302)
        build_context.assert_called_once_with(bucket, [source])
        bucket_manager.filter.return_value.update.assert_called_once()
        enqueue.assert_called_once_with([302], context=context, bucket_id=1)

    def test_recover_existing_success_output_deletes_bucket(self):
        bucket = self._bucket(count=2)
        source = self._source()
        output = SimpleNamespace(id=303, schedule_result=True, schedule_at=None)
        with (
            mock.patch("apps.notice.send_service._bucket_source_logs", return_value=[source]),
            mock.patch("apps.notice.send_service._find_bucket_output_log", return_value=output),
            mock.patch("apps.notice.send_service._delete_bucket") as delete_bucket,
            mock.patch("apps.notice.send_service._enqueue_notice_batch") as enqueue,
        ):
            result = recover_convergence_bucket(bucket)
        self.assertEqual(result, 303)
        delete_bucket.assert_called_once_with(1)
        enqueue.assert_not_called()


class SummaryTitleAndOverdueDedupTests(SimpleTestCase):
    def test_rtx_summary_title_falls_back_to_rendered_body_first_line(self):
        from apps.notice.send_service import _summary_source_title

        log = SimpleNamespace(
            id=1,
            msg_type=["rtx"],
            event_type="risk_process",
            title="",
            relate_id="risk-1",
        )
        with (
            mock.patch(
                "apps.notice.send_service.build_notice_context",
                return_value={"risk": {"title": "风险A"}},
            ),
            mock.patch("apps.notice.send_service.load_strategy_rule", return_value=None),
            mock.patch(
                "apps.notice.send_service.resolve_template",
                return_value={"title": "", "body": "**【待处理】{{risk.title}}**\n详情"},
            ),
            mock.patch(
                "apps.notice.send_service.render_template",
                return_value={"title": "", "body": "**【待处理】风险A**\n> 详情"},
            ),
        ):
            title = _summary_source_title(log)
        self.assertEqual(title, "【待处理】风险A")

    def test_summary_title_falls_back_to_risk_title_when_body_empty(self):
        from apps.notice.send_service import _summary_source_title

        log = SimpleNamespace(id=1, msg_type=["rtx"], event_type="risk_process", title="", relate_id="risk-1")
        with (
            mock.patch(
                "apps.notice.send_service.build_notice_context",
                return_value={"risk": {"title": "风险B"}},
            ),
            mock.patch("apps.notice.send_service.load_strategy_rule", return_value=None),
            mock.patch(
                "apps.notice.send_service.resolve_template",
                return_value={"title": "", "body": ""},
            ),
            mock.patch(
                "apps.notice.send_service.render_template",
                return_value={"title": "", "body": ""},
            ),
        ):
            title = _summary_source_title(log)
        self.assertEqual(title, "风险B")

    def test_overdue_dedup_key_includes_reminder_seq(self):
        rule_manager = mock.MagicMock()
        rule_manager.filter.return_value.order_by.return_value = []
        log_manager = mock.MagicMock()
        log_manager.filter.return_value.first.return_value = None
        log_manager.create.side_effect = [SimpleNamespace(id=11), SimpleNamespace(id=12)]
        with (
            mock.patch("apps.notice.send_service.NoticeConvergenceRule.objects", rule_manager),
            mock.patch("apps.notice.send_service.NoticeLogV2.objects", log_manager),
            mock.patch("apps.notice.send_service.transaction.atomic", nullcontext),
            mock.patch("apps.notice.send_service._enqueue_notice_batch") as enqueue,
        ):
            first = emit_notice_event(
                event_type="overdue",
                risk_id="risk-1",
                cycle_no=1,
                reminder_seq=1,
                batches=[{"channel": "rtx", "batch_key": "processor", "receivers": ["alice"]}],
            )
            second = emit_notice_event(
                event_type="overdue",
                risk_id="risk-1",
                cycle_no=1,
                reminder_seq=2,
                batches=[{"channel": "rtx", "batch_key": "processor", "receivers": ["alice"]}],
            )
        keys = [call.kwargs["dedup_key"] for call in log_manager.create.call_args_list]
        self.assertEqual(first["log_ids"], [11])
        self.assertEqual(second["log_ids"], [12])
        self.assertNotEqual(keys[0], keys[1])
        self.assertEqual(
            keys[0],
            build_dedup_key("notice_event", "overdue", "risk-1", 1, 1, "rtx"),
        )
        self.assertEqual(
            keys[1],
            build_dedup_key("notice_event", "overdue", "risk-1", 1, 2, "rtx"),
        )
        self.assertEqual(enqueue.call_count, 2)

    def test_overdue_requires_reminder_seq(self):
        with self.assertRaises(ValidationError):
            emit_notice_event(
                event_type="overdue",
                risk_id="risk-1",
                batches=[{"channel": "rtx", "batch_key": "processor", "receivers": ["alice"]}],
            )

    def test_close_misreport_dedup_key_ignores_source_id(self):
        rule_manager = mock.MagicMock()
        rule_manager.filter.return_value.order_by.return_value = []
        log_manager = mock.MagicMock()
        log_manager.filter.return_value.first.return_value = None
        log_manager.create.side_effect = [SimpleNamespace(id=21), SimpleNamespace(id=22)]
        with (
            mock.patch("apps.notice.send_service.NoticeConvergenceRule.objects", rule_manager),
            mock.patch("apps.notice.send_service.NoticeLogV2.objects", log_manager),
            mock.patch("apps.notice.send_service.transaction.atomic", nullcontext),
            mock.patch("apps.notice.send_service._enqueue_notice_batch"),
        ):
            emit_notice_event(
                event_type="close_misreport",
                risk_id="risk-1",
                cycle_no=3,
                source_id="close-attempt-1",
                batches=[{"channel": "mail", "batch_key": "processor", "receivers": ["alice"]}],
            )
            emit_notice_event(
                event_type="close_misreport",
                risk_id="risk-1",
                cycle_no=3,
                source_id="close-attempt-2",
                batches=[{"channel": "mail", "batch_key": "processor", "receivers": ["alice"]}],
            )
        keys = [call.kwargs["dedup_key"] for call in log_manager.create.call_args_list]
        self.assertEqual(keys[0], keys[1])
        self.assertEqual(
            keys[0],
            build_dedup_key("notice_event", "close_misreport", "risk-1", 3, "mail", "processor"),
        )

    def test_dedup_key_source_id_policy_by_event_type(self):
        from apps.notice.send_service import _build_emit_dedup_key

        base = {"risk_id": "risk-1", "cycle_no": 1, "channel": "rtx", "batch_key": "processor"}
        self.assertEqual(
            _build_emit_dedup_key(event_type="confirm", source_id="a", **base),
            _build_emit_dedup_key(event_type="confirm", source_id="b", **base),
        )
        self.assertEqual(
            _build_emit_dedup_key(event_type="escalate", source_id="a", **base),
            _build_emit_dedup_key(event_type="escalate", source_id="b", **base),
        )
        self.assertNotEqual(
            _build_emit_dedup_key(event_type="package_failed", source_id="a", **base),
            _build_emit_dedup_key(event_type="package_failed", source_id="b", **base),
        )
        self.assertNotEqual(
            _build_emit_dedup_key(event_type="risk_process", source_id="a", **base),
            _build_emit_dedup_key(event_type="risk_process", source_id="b", **base),
        )
