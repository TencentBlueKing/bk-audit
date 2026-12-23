# -*- coding: utf-8 -*-
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from apps.notice.models import NoticeGroup
from apps.notice.parser import IgnoreMemberVariableParser
from apps.notice.serializers import EditNoticeGroupSerializer, NoticeGroupInfoSerializer
from apps.notice.utils import mask_sensitive_data
from services.web.risk.parser import RiskNoticeParser
from services.web.strategy_v2.notice_config_validator import (
    NoticeConfigError,
    validate_deadline_config,
    validate_notice_template_config,
)


class NoticeGroupCompatibilityTests(SimpleTestCase):
    def test_serializer_normalizes_legacy_members(self):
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

    def test_risk_and_ignore_parsers_accept_typed_and_legacy_members(self):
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
        self.assertEqual(set(IgnoreMemberVariableParser().parse_groups([group])), {"bob", "carol"})

    def test_wecom_group_switch_and_bot_key_encryption(self):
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

    def test_bot_key_display_permission_and_audit_sanitization(self):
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
            self.assertEqual(NoticeGroupInfoSerializer(group).data["wecom_groups"][0]["bot_key"], "secret")
        with mock.patch("apps.notice.serializers._can_view_wecom_secret", return_value=False):
            self.assertEqual(NoticeGroupInfoSerializer(group).data["wecom_groups"][0]["bot_key"], "******")

        request_data = {"wecom_groups": [{"chat_id": "chat-1", "bot_key": "secret"}]}
        masked = mask_sensitive_data(request_data)
        self.assertEqual(masked["wecom_groups"][0]["bot_key"], "******")
        self.assertEqual(request_data["wecom_groups"][0]["bot_key"], "secret")


class NoticeConfigValidatorTests(SimpleTestCase):
    def test_valid_deadline_config(self):
        validate_deadline_config(
            {
                "enabled": True,
                "duration": {"value": 7, "unit": "day"},
                "reminder": {"interval": 1, "unit": "day", "max_count": 7},
                "escalation": {"enabled": True, "delay": 14, "unit": "day", "user_group_id": 1},
            }
        )

    def test_disabled_deadline_allows_empty(self):
        validate_deadline_config({"enabled": False})

    def test_enabled_deadline_requires_duration(self):
        with self.assertRaises(NoticeConfigError):
            validate_deadline_config({"enabled": True})

    def test_invalid_duration_unit(self):
        with self.assertRaises(NoticeConfigError):
            validate_deadline_config({"enabled": True, "duration": {"value": 7, "unit": "week"}})

    def test_reminder_requires_max_count_when_not_unlimited(self):
        with self.assertRaises(NoticeConfigError):
            validate_deadline_config(
                {"enabled": True, "duration": {"value": 7, "unit": "day"}, "reminder": {"interval": 1, "unit": "day"}}
            )
        validate_deadline_config(
            {
                "enabled": True,
                "duration": {"value": 7, "unit": "day"},
                "reminder": {"interval": 1, "unit": "day", "unlimited": True},
            }
        )

    def test_custom_template_requires_four_channels(self):
        with self.assertRaises(NoticeConfigError):
            validate_notice_template_config({"mode": "custom", "templates": {"rtx": {"body": "x"}}})

    def test_default_template_without_templates_ok(self):
        validate_notice_template_config({"mode": "default"})
