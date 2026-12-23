# -*- coding: utf-8 -*-
from types import SimpleNamespace
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from apps.notice.handlers.base import NoticeHandler
from apps.notice.models import (
    NoticeConvergenceBucket,
    NoticeLogV2,
    NoticePlatformTemplate,
)
from apps.notice.tasks import send_notice_from_db
from apps.notice.utils import validate_new_chain_notice_log


class FakeQuerySet:
    def __init__(self, result):
        self.result = result

    def values(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def distinct(self):
        return self.result


class FakeManager:
    def __init__(self):
        self.calls = []

    def filter(self, **kwargs):
        self.calls.append(kwargs)
        if len(self.calls) == 1:
            return FakeQuerySet([{"relate_type": "risk", "agg_key": ""}])
        return FakeQuerySet([])


class NoticeIsolationTests(SimpleTestCase):
    def test_old_scanner_only_scans_legacy_rows(self):
        manager = FakeManager()
        handler = mock.MagicMock()
        fn = send_notice_from_db
        while hasattr(fn, "__wrapped__"):
            fn = fn.__wrapped__

        with mock.patch("apps.notice.tasks.NoticeLogV2.objects", manager), mock.patch(
            "apps.notice.tasks.NoticeHandler", return_value=handler
        ):
            fn()

        self.assertEqual(len(manager.calls), 2)
        for call in manager.calls:
            self.assertIs(call.get("event_type__isnull"), True)
        handler.send.assert_called_once()

    def test_old_handler_skips_new_chain_rows(self):
        class DummyAggregator:
            def __init__(self, **kwargs):
                pass

            def load_agg_config(self):
                return True, 1, 0

            def update_agg_time(self):
                pass

        old_notice = SimpleNamespace(
            id=1,
            event_type=None,
            receivers=[],
            msg_type=[],
            title="old_title",
            content="old_content",
            save=mock.Mock(),
        )
        new_notice = SimpleNamespace(
            id=2,
            event_type="risk_process",
            receivers=["user"],
            msg_type=["rtx"],
            title="new_title",
            content="new_content",
            save=mock.Mock(),
        )
        with mock.patch("apps.notice.handlers.base.AGGREGATORS", {"": DummyAggregator}):
            NoticeHandler(0, "risk", "", [old_notice, new_notice]).send()
        old_notice.save.assert_called_once()
        new_notice.save.assert_not_called()
        self.assertEqual(new_notice.title, "new_title")
        self.assertEqual(new_notice.content, "new_content")

        # 独立调用旧发送分支也不得修改新链路行
        new_notice.save.reset_mock()
        with mock.patch("apps.notice.handlers.base.BUILDERS", {"risk": mock.MagicMock()}):
            NoticeHandler(0, "risk", "", [new_notice])._send(new_notice, need_agg=False)
        new_notice.save.assert_not_called()

    def test_new_chain_log_validation_across_model_write_paths(self):
        validate_new_chain_notice_log(event_type="risk_process", msg_type=["rtx"], converge_status="summary")
        validate_new_chain_notice_log(event_type="risk_process", msg_type=["wecom_group"], converge_status="normal")
        invalid_cases = [
            {"event_type": "", "msg_type": ["rtx"], "converge_status": "normal"},
            {"event_type": "convergence", "msg_type": ["rtx"], "converge_status": "normal"},
            {"event_type": "risk_process", "msg_type": ["weixin"], "converge_status": "normal"},
            {"event_type": "risk_process", "msg_type": ["rtx", "mail"], "converge_status": "normal"},
            {"event_type": "risk_process", "msg_type": "rtx", "converge_status": "normal"},
            {"event_type": "risk_process", "msg_type": ["rtx"], "converge_status": "bad"},
        ]
        for kwargs in invalid_cases:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValidationError):
                validate_new_chain_notice_log(**kwargs)

        with self.assertRaises(ValidationError):
            NoticeLogV2(event_type="", msg_type=["rtx"], converge_status="normal").clean()
        with self.assertRaises(ValidationError):
            NoticeLogV2(event_type="risk_process", msg_type=["weixin"], converge_status="normal").save()
        with self.assertRaises(ValidationError):
            NoticeLogV2.objects.create(event_type="", msg_type=["rtx"], converge_status="normal")
        with self.assertRaises(ValidationError):
            NoticeLogV2.objects.bulk_create(
                [NoticeLogV2(event_type="risk_process", msg_type=["rtx", "mail"], converge_status="normal")]
            )

    def test_model_channel_choices_and_non_empty_event_type_constraint(self):
        constraint_names = {constraint.name for constraint in NoticeLogV2._meta.constraints}
        self.assertIn("notice_logv2_event_type_not_empty", constraint_names)
        template_channels = {value for value, _ in NoticePlatformTemplate._meta.get_field("channel").choices}
        bucket_channels = {value for value, _ in NoticeConvergenceBucket._meta.get_field("channel").choices}
        self.assertEqual(template_channels, {"rtx", "mail", "voice", "sms"})
        self.assertEqual(bucket_channels, {"rtx", "mail", "voice", "sms", "wecom_group"})
