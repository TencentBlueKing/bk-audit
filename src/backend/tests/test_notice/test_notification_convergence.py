# -*- coding: utf-8 -*-
from contextlib import nullcontext
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from apps.notice import send_service
from apps.notice.constants import (
    NOTICE_CONVERGENCE_ITEM_LIMIT,
    NOTICE_CONVERGENCE_LOG_ID_LIMIT,
    ConvergeBucketStatus,
    ConvergeStatus,
)
from apps.notice.send_service import (
    _append_log_to_convergence_bucket,
    _build_convergence_item_list,
    _build_emit_dedup_key,
    _summary_source_title,
    build_convergence_context,
    emit_notice_event,
    recover_convergence_bucket,
    settle_convergence_bucket,
)
from apps.notice.utils import build_dedup_key


class EmitNoticeEventTests(SimpleTestCase):
    def _empty_rule_manager(self):
        manager = mock.MagicMock()
        manager.filter.return_value.order_by.return_value = []
        return manager

    def test_emit_normal_event_and_duplicate_idempotency(self):
        created = SimpleNamespace(id=11)
        existing = SimpleNamespace(id=7, converge_status=ConvergeStatus.NORMAL.value)
        log_manager = mock.MagicMock()
        log_manager.filter.return_value.first.side_effect = [None, existing]
        log_manager.create.return_value = created
        with (
            mock.patch("apps.notice.send_service.NoticeConvergenceRule.objects", self._empty_rule_manager()),
            mock.patch("apps.notice.send_service.NoticeLogV2.objects", log_manager),
            mock.patch("apps.notice.send_service.transaction.atomic", nullcontext),
            mock.patch("apps.notice.send_service._enqueue_notice_batch") as enqueue,
        ):
            first = emit_notice_event(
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
            second = emit_notice_event(
                event_type="risk_process",
                risk_id="risk-1",
                scene_id=3,
                cycle_no=2,
                batches=[
                    {
                        "channel": "rtx",
                        "batch_key": "processor",
                        "receivers": ["alice", "bob"],
                    }
                ],
            )
        self.assertEqual(first, {"log_ids": [11], "held": False})
        self.assertEqual(second, {"log_ids": [7], "held": False})
        kwargs = log_manager.create.call_args.kwargs
        self.assertEqual(kwargs["receivers"], ["alice", "bob"])
        self.assertEqual(kwargs["msg_type"], ["rtx"])
        self.assertEqual(kwargs["converge_status"], ConvergeStatus.NORMAL.value)
        self.assertFalse(kwargs["is_test"])
        self.assertEqual(
            kwargs["dedup_key"],
            build_dedup_key("notice_event", "risk_process", "risk-1", 2, "rtx", "processor", ""),
        )
        enqueue.assert_called_once_with([11])

    def test_emit_converged_event_keeps_batch_and_buckets_per_recipient(self):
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
        self.assertEqual(log_manager.create.call_args.kwargs["converge_status"], ConvergeStatus.HELD.value)
        self.assertEqual([call.kwargs["final_recipient"] for call in append.call_args_list], ["alice", "bob"])
        self.assertTrue(all(call.kwargs["log_id"] == 12 for call in append.call_args_list))
        enqueue.assert_not_called()

    def test_emit_validation_rejects_invalid_args_and_disabled_group_channel(self):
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
                            "receivers": [{"chat_id": "chat-1", "bot_key": "key-1"}],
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

    def test_append_bucket_dedups_same_log_and_caps_log_ids(self):
        now = datetime(2026, 12, 28, 10, 0, tzinfo=dt_timezone.utc)
        bucket = self._bucket(
            notice_log_ids=[101],
            count=1,
            window_end=now + timedelta(minutes=5),
        )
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
                now=now,
            )
            self.assertEqual((bucket.count, bucket.notice_log_ids), (1, [101]))
            bucket.notice_log_ids = list(range(1, NOTICE_CONVERGENCE_LOG_ID_LIMIT + 1))
            bucket.count = NOTICE_CONVERGENCE_LOG_ID_LIMIT
            _append_log_to_convergence_bucket(
                rule=rule,
                event_type="risk_process",
                final_recipient="alice",
                channel="rtx",
                scene_id=3,
                log_id=999,
                now=now,
            )
        self.assertEqual(bucket.count, NOTICE_CONVERGENCE_LOG_ID_LIMIT + 1)
        self.assertEqual(len(bucket.notice_log_ids), NOTICE_CONVERGENCE_LOG_ID_LIMIT)

    def test_summary_title_prefers_stored_title_or_content(self):
        titled = SimpleNamespace(
            id=1,
            msg_type=["mail"],
            event_type="risk_process",
            title="已落库标题",
            content="已落库正文",
            relate_id="risk-1",
        )
        with mock.patch("apps.notice.send_service.render_template") as mocked_render:
            self.assertEqual(_summary_source_title(titled), "已落库标题")
            mocked_render.assert_not_called()

        body_only = SimpleNamespace(
            id=2,
            msg_type=["rtx"],
            event_type="risk_process",
            title="",
            content="**【待处理】风险A**\n> 详情",
            relate_id="risk-1",
        )
        with mock.patch("apps.notice.send_service.render_template") as mocked_render:
            self.assertEqual(_summary_source_title(body_only), "【待处理】风险A")
            mocked_render.assert_not_called()

    def test_rtx_summary_title_falls_back_to_rendered_body_or_risk_title(self):
        log = SimpleNamespace(id=1, msg_type=["rtx"], event_type="risk_process", title="", relate_id="risk-1")
        with (
            mock.patch("apps.notice.send_service.build_notice_context", return_value={"risk": {"title": "风险A"}}),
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
            self.assertEqual(_summary_source_title(log), "【待处理】风险A")
        with (
            mock.patch("apps.notice.send_service.build_notice_context", return_value={"risk": {"title": "风险B"}}),
            mock.patch("apps.notice.send_service.load_strategy_rule", return_value=None),
            mock.patch("apps.notice.send_service.resolve_template", return_value={"title": "", "body": ""}),
            mock.patch("apps.notice.send_service.render_template", return_value={"title": "", "body": ""}),
        ):
            self.assertEqual(_summary_source_title(log), "风险B")

    def test_convergence_context_and_item_list_limit(self):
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
        self.assertEqual(convergence["url"], "https://audit.example.com")
        self.assertEqual(convergence["item_list"].count("；"), NOTICE_CONVERGENCE_ITEM_LIMIT)
        self.assertTrue(convergence["item_list"].endswith("等共25条"))

        with mock.patch("apps.notice.send_service._summary_source_title", return_value="很长的标题" * 50):
            item_list = _build_convergence_item_list(self._bucket(count=20), sources[:20])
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
            "status": ConvergeBucketStatus.SENDING.value,
            "active_key": None,
            "count": 2,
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

    def test_dispatch_count_one_and_summary_outputs(self):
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
            result = send_service._dispatch_bucket_output(self._bucket(count=1), [source])
        self.assertEqual(result, 301)
        kwargs = log_manager.create.call_args.kwargs
        self.assertEqual(kwargs["receivers"], ["alice"])
        self.assertEqual(kwargs["msg_type"], ["rtx"])
        self.assertEqual(kwargs["converge_status"], ConvergeStatus.NORMAL.value)
        enqueue.assert_called_once_with([301], context=None, bucket_id=1)

        output = SimpleNamespace(id=302, schedule_result=None, schedule_at=None)
        context = {"convergence": {"count": "2"}}
        with (
            mock.patch("apps.notice.send_service._find_bucket_output_log", return_value=output),
            mock.patch("apps.notice.send_service.build_convergence_context", return_value=context),
            mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects"),
            mock.patch("apps.notice.send_service._enqueue_notice_batch") as enqueue,
        ):
            result = send_service._dispatch_bucket_output(self._bucket(), [source])
        self.assertEqual(result, 302)
        enqueue.assert_called_once_with([302], context=context, bucket_id=1)

    def test_settle_bucket_claims_once_and_dispatches(self):
        bucket = self._bucket(status=ConvergeBucketStatus.ACTIVE.value, active_key="risk_process:alice:rtx:3")
        manager = mock.MagicMock()
        manager.filter.return_value.update.return_value = 1
        filter_after = mock.MagicMock()
        filter_after.first.return_value = bucket
        manager.filter.side_effect = [manager.filter.return_value, filter_after]
        with (
            mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects", manager),
            mock.patch("apps.notice.send_service._bucket_source_logs", return_value=[self._source()]),
            mock.patch("apps.notice.send_service._dispatch_bucket_output", return_value=201) as dispatch,
        ):
            self.assertEqual(settle_convergence_bucket(1), 201)
            dispatch.assert_called_once()

        manager = mock.MagicMock()
        manager.filter.return_value.update.return_value = 0
        with mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects", manager):
            self.assertIsNone(settle_convergence_bucket(1))

    def test_settle_bucket_enqueue_failure_resets_active_for_retry(self):
        bucket = self._bucket(status=ConvergeBucketStatus.ACTIVE.value)
        manager = mock.MagicMock()
        manager.filter.return_value.update.return_value = 1
        filter_after = mock.MagicMock()
        filter_after.first.return_value = bucket
        manager.filter.side_effect = [manager.filter.return_value, filter_after]
        with (
            mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects", manager),
            mock.patch("apps.notice.send_service._bucket_source_logs", return_value=[self._source()]),
            mock.patch(
                "apps.notice.send_service._dispatch_bucket_output",
                side_effect=send_service.NoticeBucketEnqueueError("broker down"),
            ),
            mock.patch("apps.notice.send_service._mark_bucket_failed") as mark_failed,
            mock.patch("apps.notice.send_service._reset_bucket_for_retry") as reset,
        ):
            self.assertIsNone(settle_convergence_bucket(1))
        mark_failed.assert_not_called()
        reset.assert_called_once_with(1)

        output = SimpleNamespace(id=305, schedule_result=None, schedule_at=None)
        with (
            mock.patch("apps.notice.send_service._find_bucket_output_log", return_value=output),
            mock.patch("apps.notice.send_service.build_convergence_context", return_value={"convergence": {}}),
            mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects"),
            mock.patch("apps.notice.send_service._enqueue_notice_batch", side_effect=RuntimeError("broker down")),
        ):
            with self.assertRaises(send_service.NoticeBucketEnqueueError):
                send_service._dispatch_bucket_output(self._bucket(), [self._source()])

    def test_recover_bucket_reuses_output_or_deletes_success(self):
        bucket = self._bucket()
        source = self._source()
        output = SimpleNamespace(id=303, schedule_result=True, schedule_at=None)
        with (
            mock.patch("apps.notice.send_service._bucket_source_logs", return_value=[source]),
            mock.patch("apps.notice.send_service._find_bucket_output_log", return_value=output),
            mock.patch("apps.notice.send_service._delete_bucket") as delete_bucket,
            mock.patch("apps.notice.send_service._enqueue_notice_batch") as enqueue,
        ):
            self.assertEqual(recover_convergence_bucket(bucket), 303)
        delete_bucket.assert_called_once_with(1)
        enqueue.assert_not_called()

        output = SimpleNamespace(id=304, schedule_result=None, schedule_at=None)
        with (
            mock.patch("apps.notice.send_service._bucket_source_logs", return_value=[source]),
            mock.patch("apps.notice.send_service._find_bucket_output_log", return_value=output),
            mock.patch("apps.notice.send_service.build_convergence_context", return_value={"convergence": {}}),
            mock.patch("apps.notice.send_service.NoticeConvergenceBucket.objects"),
            mock.patch("apps.notice.send_service._enqueue_notice_batch") as enqueue,
        ):
            self.assertEqual(recover_convergence_bucket(bucket), 304)
        enqueue.assert_called_once()
        self.assertEqual(enqueue.call_args.kwargs["bucket_id"], 1)


class DedupKeyTests(SimpleTestCase):
    def test_overdue_includes_reminder_seq_and_requires_it(self):
        rule_manager = mock.MagicMock()
        rule_manager.filter.return_value.order_by.return_value = []
        log_manager = mock.MagicMock()
        log_manager.filter.return_value.first.return_value = None
        log_manager.create.side_effect = [SimpleNamespace(id=11), SimpleNamespace(id=12)]
        with (
            mock.patch("apps.notice.send_service.NoticeConvergenceRule.objects", rule_manager),
            mock.patch("apps.notice.send_service.NoticeLogV2.objects", log_manager),
            mock.patch("apps.notice.send_service.transaction.atomic", nullcontext),
            mock.patch("apps.notice.send_service._enqueue_notice_batch"),
        ):
            emit_notice_event(
                event_type="overdue",
                risk_id="risk-1",
                cycle_no=1,
                reminder_seq=1,
                batches=[{"channel": "rtx", "batch_key": "processor", "receivers": ["alice"]}],
            )
            emit_notice_event(
                event_type="overdue",
                risk_id="risk-1",
                cycle_no=1,
                reminder_seq=2,
                batches=[{"channel": "rtx", "batch_key": "processor", "receivers": ["alice"]}],
            )
        keys = [call.kwargs["dedup_key"] for call in log_manager.create.call_args_list]
        self.assertNotEqual(keys[0], keys[1])
        self.assertEqual(keys[0], build_dedup_key("notice_event", "overdue", "risk-1", 1, 1, "rtx"))
        self.assertEqual(keys[1], build_dedup_key("notice_event", "overdue", "risk-1", 1, 2, "rtx"))
        with self.assertRaises(ValidationError):
            emit_notice_event(
                event_type="overdue",
                risk_id="risk-1",
                batches=[{"channel": "rtx", "batch_key": "processor", "receivers": ["alice"]}],
            )

    def test_close_misreport_ignores_source_id_and_other_event_policies(self):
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
            for source_id in ("close-attempt-1", "close-attempt-2"):
                emit_notice_event(
                    event_type="close_misreport",
                    risk_id="risk-1",
                    cycle_no=3,
                    source_id=source_id,
                    batches=[{"channel": "mail", "batch_key": "processor", "receivers": ["alice"]}],
                )
        keys = [call.kwargs["dedup_key"] for call in log_manager.create.call_args_list]
        self.assertEqual(keys[0], keys[1])
        self.assertEqual(
            keys[0],
            build_dedup_key("notice_event", "close_misreport", "risk-1", 3, "mail", "processor"),
        )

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
