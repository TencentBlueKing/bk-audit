# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on
an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""
from types import SimpleNamespace
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from apps.audit.sanitizers import mask_sensitive_data
from apps.notice.handlers.base import NoticeHandler
from apps.notice.models import (
    NoticeConvergenceBucket,
    NoticeGroup,
    NoticeLogV2,
    NoticePlatformTemplate,
)
from apps.notice.parser import IgnoreMemberVariableParser
from apps.notice.serializers import EditNoticeGroupSerializer, NoticeGroupInfoSerializer
from apps.notice.tasks import send_notice_from_db
from apps.notice.utils import validate_new_chain_notice_log
from services.web.risk.parser import RiskNoticeParser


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


class Stage1IsolationTests(SimpleTestCase):
    def test_send_notice_from_db_only_scans_legacy_rows(self):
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

    def test_old_handler_skips_new_chain_row(self):
        notice = SimpleNamespace(
            id=1,
            event_type="risk_process",
            receivers=["user"],
            msg_type=["rtx"],
            title="new_title",
            content="new_content",
            save=mock.Mock(),
        )
        with mock.patch("apps.notice.handlers.base.BUILDERS", {"risk": mock.MagicMock()}):
            NoticeHandler(0, "risk", "", [notice])._send(notice, need_agg=False)
        notice.save.assert_not_called()
        self.assertEqual(notice.title, "new_title")
        self.assertEqual(notice.content, "new_content")

    def test_send_aggregation_branch_skips_new_chain_row(self):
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


class NewChainDataConstraintTests(SimpleTestCase):
    def test_validate_new_chain_notice_log(self):
        validate_new_chain_notice_log(event_type="risk_process", msg_type=["rtx"], converge_status="summary")
        validate_new_chain_notice_log(event_type="risk_process", msg_type=["wecom_group"], converge_status="normal")
        for kwargs in [
            {"event_type": "", "msg_type": ["rtx"], "converge_status": "normal"},
            {"event_type": "convergence", "msg_type": ["rtx"], "converge_status": "normal"},
            {"event_type": "risk_process", "msg_type": ["weixin"], "converge_status": "normal"},
            {"event_type": "risk_process", "msg_type": ["rtx", "mail"], "converge_status": "normal"},
            {"event_type": "risk_process", "msg_type": "rtx", "converge_status": "normal"},
            {"event_type": "risk_process", "msg_type": ["rtx"], "converge_status": "bad"},
        ]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValidationError):
                validate_new_chain_notice_log(**kwargs)

    def test_notice_log_clean_rejects_empty_event_type(self):
        notice = NoticeLogV2(event_type="", msg_type=["rtx"], converge_status="normal")
        with self.assertRaises(ValidationError):
            notice.clean()

    def test_notice_log_save_and_create_reject_invalid_new_chain(self):
        notice = NoticeLogV2(event_type="risk_process", msg_type=["weixin"], converge_status="normal")
        with self.assertRaises(ValidationError):
            notice.save()
        with self.assertRaises(ValidationError):
            NoticeLogV2.objects.create(event_type="", msg_type=["rtx"], converge_status="normal")

    def test_notice_log_bulk_create_rejects_invalid_new_chain(self):
        notice = NoticeLogV2(event_type="risk_process", msg_type=["rtx", "mail"], converge_status="normal")
        with self.assertRaises(ValidationError):
            NoticeLogV2.objects.bulk_create([notice])

    def test_notice_log_has_non_empty_event_type_constraint(self):
        names = {constraint.name for constraint in NoticeLogV2._meta.constraints}
        self.assertIn("notice_logv2_event_type_not_empty", names)

    def test_model_channel_choices(self):
        template_channels = {value for value, _ in NoticePlatformTemplate._meta.get_field("channel").choices}
        bucket_channels = {value for value, _ in NoticeConvergenceBucket._meta.get_field("channel").choices}
        self.assertEqual(template_channels, {"rtx", "mail", "voice", "sms"})
        self.assertEqual(bucket_channels, {"rtx", "mail", "voice", "sms", "wecom_group"})


class GroupMemberCompatibilityTests(SimpleTestCase):
    def test_serializer_normalizes_legacy_string_members(self):
        serializer = EditNoticeGroupSerializer(
            data={
                "group_name": "synthetic_notice",
                "group_member": ["alice", "$OPERATOR", {"type": "email", "value": "a@example.com"}],
                "notice_config": [{"msg_type": "mail"}],
            }
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(
            serializer.validated_data["group_member"],
            [
                {"type": "user", "value": "alice"},
                {"type": "role", "value": "责任人"},
                {"type": "email", "value": "a@example.com"},
            ],
        )

    def test_risk_parser_handles_typed_and_legacy_members(self):
        group = NoticeGroup(
            group_id=1,
            group_member=[
                {"type": "user", "value": "bob"},
                {"type": "role", "value": "责任人"},
                {"type": "role", "value": "责任人上级"},
                "carol",
            ],
        )
        risk = SimpleNamespace(operator=["alice"])
        fake_resource = SimpleNamespace(user_manage=SimpleNamespace(retrieve_leader=lambda id: "leader"))
        with mock.patch("apps.notice.parser.resource", fake_resource):
            members = RiskNoticeParser(risk=risk).parse_groups([group])
        self.assertEqual(set(members), {"alice", "bob", "carol", "leader"})

    def test_ignore_parser_handles_typed_members_without_type_error(self):
        group = NoticeGroup(
            group_id=1,
            group_member=[{"type": "user", "value": "bob"}, {"type": "role", "value": "责任人"}, "$OPERATOR"],
        )
        self.assertEqual(IgnoreMemberVariableParser().parse_groups([group]), ["bob"])

    def test_wecom_groups_require_feature_switch(self):
        data = {
            "group_name": "synthetic_notice",
            "group_member": ["alice"],
            "notice_config": [{"msg_type": "mail"}],
            "wecom_groups": [{"chat_id": "chat-1", "bot_key": "secret"}],
        }
        with mock.patch("apps.notice.serializers.is_wecom_group_enabled", return_value=False):
            serializer = EditNoticeGroupSerializer(data=data)
            self.assertFalse(serializer.is_valid())
            self.assertIn("wecom_groups", serializer.errors)
        with mock.patch("apps.notice.serializers.is_wecom_group_enabled", return_value=True), mock.patch(
            "apps.notice.serializers.encrypt_bot_key", return_value="enc:secret"
        ):
            serializer = EditNoticeGroupSerializer(data=data)
            self.assertTrue(serializer.is_valid(), serializer.errors)
            self.assertEqual(serializer.validated_data["wecom_groups"][0]["bot_key"], "enc:secret")

    def test_serializer_decrypts_wecom_group_bot_key_for_display(self):
        group = NoticeGroup(
            group_id=1,
            group_name="group",
            group_member=[],
            notice_config=[],
            wecom_groups=[{"chat_id": "chat-1", "bot_key": "enc:secret"}],
        )
        with mock.patch("apps.notice.serializers._can_view_wecom_secret", return_value=True), mock.patch(
            "apps.notice.serializers.decrypt_bot_key", return_value="secret"
        ):
            data = NoticeGroupInfoSerializer(group).data
        self.assertEqual(data["wecom_groups"][0]["bot_key"], "secret")

    def test_serializer_masks_wecom_group_bot_key_without_edit_permission(self):
        group = NoticeGroup(
            group_id=1,
            group_name="group",
            group_member=[],
            notice_config=[],
            wecom_groups=[{"chat_id": "chat-1", "bot_key": "enc:secret"}],
        )
        with mock.patch("apps.notice.serializers._can_view_wecom_secret", return_value=False):
            data = NoticeGroupInfoSerializer(group).data
        self.assertEqual(data["wecom_groups"][0]["bot_key"], "******")

    def test_audit_sanitizer_masks_nested_bot_key(self):
        request_data = {
            "group_name": "group",
            "wecom_groups": [
                {"chat_id": "chat-1", "bot_key": "secret"},
            ],
        }
        masked = mask_sensitive_data(request_data)
        self.assertEqual(masked["wecom_groups"][0]["bot_key"], "******")
        self.assertEqual(request_data["wecom_groups"][0]["bot_key"], "secret")
