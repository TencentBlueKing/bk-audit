# -*- coding: utf-8 -*-
import datetime
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from apps.notice.constants import NoticeChannel
from apps.notice.models import NoticeGroup
from apps.notice.parser import IgnoreMemberVariableParser
from apps.notice.serializers import EditNoticeGroupSerializer, NoticeGroupInfoSerializer
from apps.notice.utils import mask_sensitive_data
from services.web.risk import deadline as deadline_module
from services.web.risk import tasks as tasks_module
from services.web.risk.notice_target import (
    build_notice_batches,
    build_target_snapshot,
    resolve_recipients,
    sync_processor_snapshot,
)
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

    def test_custom_template_rejects_unsupported_variable(self):
        templates = self._valid_templates()
        templates["rtx"]["body"] = "{{ unknown.x }}"
        with self.assertRaises(NoticeConfigError):
            validate_notice_template_config({"mode": "custom", "templates": templates})

    def test_custom_template_rejects_missing_mail_title(self):
        templates = self._valid_templates()
        templates["mail"]["title"] = ""
        with self.assertRaises(NoticeConfigError):
            validate_notice_template_config({"mode": "custom", "templates": templates})

    def test_custom_template_accepts_valid_templates(self):
        validate_notice_template_config({"mode": "custom", "templates": self._valid_templates()})

    @staticmethod
    def _valid_templates():
        return {
            "rtx": {"title": "", "body": "{{ risk.title }}"},
            "mail": {"title": "{{ risk.title }}", "body": "<p>{{ risk.description }}</p>"},
            "sms": {"title": "", "body": "{{ risk.title }}"},
            "voice": {"title": "", "body": "{{ risk.title }}"},
        }


def _notice_group(group_id, members, channels=None, wecom_groups=None, name="g"):
    return NoticeGroup(
        group_id=group_id,
        group_name=name,
        group_member=members,
        notice_config=[{"msg_type": c} for c in (channels or ["mail"])],
        wecom_groups=wecom_groups or [],
    )


def _notice_risk(**kwargs):
    defaults = {
        "risk_id": "risk-1",
        "scene_id": 0,
        "current_operator": [],
        "confirmer": [],
        "notice_target_snapshot": {},
        "notice_group_snapshot": [],
        "notice_users": [],
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


class NoticeTargetSnapshotTests(SimpleTestCase):
    def test_roles_are_frozen_as_users_at_creation(self):
        risk = _notice_risk(current_operator=["alice"])
        fake_resource = SimpleNamespace(user_manage=SimpleNamespace(retrieve_leader=lambda id: f"leader-{id}"))
        group = _notice_group(
            1,
            [
                {"type": "role", "value": "责任人"},
                {"type": "role", "value": "责任人上级"},
                {"type": "email", "value": "a@example.com"},
            ],
        )
        scene = SimpleNamespace(managers=["m1"], users=["u1"])
        with mock.patch("services.web.risk.notice_target.resource", fake_resource), mock.patch(
            "services.web.scene.models.Scene.objects.filter", return_value=SimpleNamespace(first=lambda: scene)
        ), mock.patch("services.web.risk.notice_target.GlobalMetaConfig.get", return_value=["admin"]):
            snapshot = build_target_snapshot(processor=[group], risk=risk)
        members = snapshot["processor"][0]["members"]
        self.assertEqual({item["value"] for item in members}, {"alice", "leader-alice", "a@example.com"})
        self.assertTrue(all(item["type"] in ("user", "email") for item in members))

    def test_scene_roles_resolve_from_scene_fields_and_system_admin_from_global_config(self):
        risk = _notice_risk(scene_id=9)
        scene = SimpleNamespace(managers=["m1"], users=["u1"])
        group = _notice_group(1, [{"type": "role", "value": "场景管理员"}, {"type": "role", "value": "场景使用者"}])
        with mock.patch(
            "services.web.scene.models.Scene.objects.filter", return_value=SimpleNamespace(first=lambda: scene)
        ):
            snapshot = build_target_snapshot(processor=[group], risk=risk)
        self.assertEqual({item["value"] for item in snapshot["processor"][0]["members"]}, {"m1", "u1"})
        with mock.patch("services.web.risk.notice_target.GlobalMetaConfig.get", return_value=["admin"]):
            snapshot = build_target_snapshot(
                processor=[_notice_group(1, [{"type": "role", "value": "系统管理员"}])], risk=risk
            )
        self.assertEqual([item["value"] for item in snapshot["processor"][0]["members"]], ["admin"])

    def test_leader_is_expanded_not_operator(self):
        risk = _notice_risk(current_operator=["alice", "bob"])
        calls = []

        def _retrieve(id):
            calls.append(id)
            return f"leader-of-{id}"

        fake_resource = SimpleNamespace(user_manage=SimpleNamespace(retrieve_leader=_retrieve))
        with mock.patch("services.web.risk.notice_target.resource", fake_resource):
            snapshot = build_target_snapshot(
                processor=[_notice_group(1, [{"type": "role", "value": "责任人上级"}])], risk=risk
            )
        self.assertEqual(calls, ["alice", "bob"])
        self.assertEqual(
            {item["value"] for item in snapshot["processor"][0]["members"]},
            {"leader-of-alice", "leader-of-bob"},
        )

    def test_resolve_recipients_does_not_overwrite_leader_with_operators(self):
        snapshot = [{"members": [{"type": "role", "value": "责任人上级"}]}]
        risk = _notice_risk(current_operator=["alice"])
        fake_resource = SimpleNamespace(user_manage=SimpleNamespace(retrieve_leader=lambda id: "boss"))
        with mock.patch("services.web.risk.notice_target.resource", fake_resource):
            self.assertEqual(resolve_recipients(snapshot, risk=risk), ["boss"])


class NoticeBatchTests(SimpleTestCase):
    def _build(self, risk, role="processor", operators=None):
        with mock.patch("services.web.risk.notice_target.is_wecom_group_enabled", return_value=False), mock.patch(
            "services.web.risk.notice_target.is_external_email_enabled", return_value=False
        ):
            return build_notice_batches(risk, role, operators=operators)

    def test_email_members_only_go_to_mail_and_are_filtered_by_switch(self):
        risk = _notice_risk(
            notice_target_snapshot={
                "processor": [
                    {
                        "group_id": 1,
                        "members": [
                            {"type": "user", "value": "alice"},
                            {"type": "email", "value": "a@example.com"},
                        ],
                        "channels": [{"msg_type": "rtx"}, {"msg_type": "mail"}],
                    }
                ]
            }
        )
        batches = self._build(risk)
        by_channel = {batch["channel"]: batch for batch in batches}
        self.assertEqual(set(by_channel), {"rtx", "mail"})
        self.assertEqual(by_channel["rtx"]["receivers"], ["alice"])
        self.assertEqual(by_channel["mail"]["receivers"], ["alice"])
        with mock.patch("services.web.risk.notice_target.is_wecom_group_enabled", return_value=False), mock.patch(
            "services.web.risk.notice_target.is_external_email_enabled", return_value=True
        ):
            batches = build_notice_batches(risk, "processor")
        by_channel = {batch["channel"]: batch for batch in batches}
        self.assertEqual(by_channel["mail"]["receivers"], ["alice", "a@example.com"])
        self.assertEqual(by_channel["rtx"]["receivers"], ["alice"])

    def test_wecom_group_batch_is_skipped_when_switch_disabled(self):
        risk = _notice_risk(
            notice_target_snapshot={
                "processor": [
                    {
                        "group_id": 1,
                        "members": [{"type": "user", "value": "alice"}],
                        "channels": [{"msg_type": "mail"}],
                        "wecom_groups": [{"chat_id": "chat-1", "bot_key": "enc:xxx"}],
                    }
                ]
            }
        )
        self.assertNotIn("wecom_group", {batch["channel"] for batch in self._build(risk)})
        with mock.patch("services.web.risk.notice_target.is_wecom_group_enabled", return_value=True), mock.patch(
            "services.web.risk.notice_target.is_external_email_enabled", return_value=False
        ):
            batches = build_notice_batches(risk, "processor")
        self.assertIn("wecom_group", {batch["channel"] for batch in batches})

    def test_legacy_fallback_uses_current_operator_and_confirmer(self):
        risk = _notice_risk(current_operator=["alice"], confirmer=["carol"])
        self.assertEqual(self._build(risk, "processor")[0]["receivers"], ["alice"])
        self.assertEqual(self._build(risk, "processor")[0]["channel"], NoticeChannel.MAIL.value)
        self.assertEqual(self._build(risk, "confirmer")[0]["receivers"], ["carol"])

    def test_processor_snapshot_has_no_role_members_after_creation(self):
        risk = _notice_risk(current_operator=["alice"])
        fake_resource = SimpleNamespace(user_manage=SimpleNamespace(retrieve_leader=lambda id: f"leader-{id}"))
        with mock.patch("services.web.risk.notice_target.resource", fake_resource):
            snapshot = build_target_snapshot(
                processor=[_notice_group(1, [{"type": "role", "value": "责任人"}, {"type": "role", "value": "责任人上级"}])],
                risk=risk,
            )
        risk.notice_target_snapshot = snapshot
        risk.current_operator = ["bob"]
        self.assertFalse(sync_processor_snapshot(risk))
        values = [item["value"] for item in risk.notice_target_snapshot["processor"][0]["members"]]
        self.assertEqual(values, ["alice", "leader-alice"])

    def test_sync_processor_snapshot_recomputes_legacy_role_snapshot(self):
        risk = _notice_risk(current_operator=["bob"])
        risk.notice_target_snapshot = {
            "processor": [
                {
                    "group_id": 1,
                    "members": [
                        {"type": "role", "value": "责任人"},
                        {"type": "role", "value": "责任人上级"},
                        {"type": "user", "value": "keep"},
                    ],
                    "channels": [{"msg_type": "mail"}],
                }
            ]
        }
        fake_resource = SimpleNamespace(user_manage=SimpleNamespace(retrieve_leader=lambda id: f"leader-{id}"))
        with mock.patch("services.web.risk.notice_target.resource", fake_resource):
            changed = sync_processor_snapshot(risk)
        self.assertTrue(changed)
        values = [item["value"] for item in risk.notice_target_snapshot["processor"][0]["members"]]
        self.assertEqual(values, ["keep", "bob", "leader-bob"])


class _NoopAtomic:
    """把 django.db.transaction.atomic 替换为无副作用上下文，避免 SimpleTestCase 触发数据库。"""

    def __call__(self, *args, **kwargs):
        if args and callable(args[0]) and not kwargs:
            return args[0]
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _fake_deadline_qs(result):
    qs = SimpleNamespace()
    qs.select_for_update = lambda: qs
    qs.filter = lambda **kwargs: qs
    qs.order_by = lambda *args: qs
    qs.first = lambda: result
    return qs


def _deadline_instance(status="pending", cycle_no=1, escalation=None, config=None):
    return SimpleNamespace(
        risk_id="risk-1",
        cycle_no=cycle_no,
        status=status,
        resolved_duration={"value": 2, "unit": "day"},
        reminder_interval={},
        escalation_user_group_id=1 if escalation else None,
        config_snapshot=config or {"escalation": escalation or {}},
        deadline_started_at=None,
        due_at=None,
        next_reminder_at=None,
        escalation_at=None,
        save=mock.Mock(),
    )


class StartDeadlineTests(SimpleTestCase):
    def _call(self, qs):
        # start_deadline 在模块导入时被 @transaction.atomic 包装，需要调用其 __wrapped__
        fn = deadline_module.start_deadline.__wrapped__
        with mock.patch("services.web.risk.deadline.RiskDeadlineInstance.objects", qs):
            fn(SimpleNamespace(risk_id="risk-1"))

    def test_starts_latest_pending_cycle(self):
        instance = _deadline_instance(cycle_no=2)
        self._call(_fake_deadline_qs(instance))
        self.assertEqual(instance.status, "active")
        self.assertIsNotNone(instance.deadline_started_at)
        self.assertIsNotNone(instance.due_at)
        self.assertIn("status", instance.save.call_args.kwargs["update_fields"])

    def test_active_cycle_is_idempotent(self):
        # 当前周期已 active（转单等场景）：filter 仅匹配 pending，取不到实例，不重置已有时限
        instance = _deadline_instance(status="active", cycle_no=1)
        filtered = {}

        def _filter(**kwargs):
            filtered.update(kwargs)
            return _fake_deadline_qs(None)

        qs = SimpleNamespace()
        qs.select_for_update = lambda: qs
        qs.filter = _filter
        self._call(qs)
        self.assertEqual(filtered.get("status"), "pending")
        self.assertEqual(filtered.get("risk_id"), "risk-1")
        self.assertIsNone(instance.deadline_started_at)

    def test_escalation_delay_supports_hour_unit(self):
        escalation = {"enabled": True, "delay": 3, "unit": "hour", "user_group_id": 1}
        instance = _deadline_instance(escalation=escalation, config={"escalation": escalation})
        self._call(_fake_deadline_qs(instance))
        self.assertIsNotNone(instance.escalation_at)
        self.assertGreater(instance.escalation_at, instance.due_at)


class DispatchOneInstanceTests(SimpleTestCase):
    def _risk(self):
        return SimpleNamespace(
            risk_id="risk-1",
            scene_id=1,
            is_deleted=False,
            current_operator=[],
            confirmer=[],
            notice_group_snapshot=[],
            notice_users=[],
            notice_target_snapshot={
                "processor": [
                    {
                        "group_id": 1,
                        "group_name": "g",
                        "members": [{"type": "user", "value": "alice"}],
                        "channels": [{"msg_type": "mail"}],
                        "wecom_groups": [],
                    }
                ]
            },
        )

    def _instance(self, **kwargs):
        defaults = {
            "risk_id": "risk-1",
            "cycle_no": 1,
            "status": "active",
            "next_reminder_at": None,
            "reminder_max_count": 2,
            "reminder_sent_count": 0,
            "reminder_interval": {"interval": 1, "unit": "day"},
            "escalation_at": None,
            "escalation_sent_at": None,
            "escalation_user_group_id": None,
            "save": mock.Mock(),
        }
        defaults.update(kwargs)
        return SimpleNamespace(**defaults)

    def _run(self, instance, risk=None, emit_side_effect=None, groups=None):
        instance_qs = SimpleNamespace(select_for_update=lambda: instance_qs, filter=lambda **kw: instance_qs)
        instance_qs.first = lambda: instance
        risk_qs = SimpleNamespace(filter=lambda **kw: SimpleNamespace(first=lambda: risk or self._risk()))
        emit = mock.Mock(side_effect=emit_side_effect)
        with mock.patch.object(tasks_module.RiskDeadlineInstance, "objects", instance_qs), mock.patch.object(
            tasks_module.Risk, "objects", risk_qs
        ), mock.patch.object(tasks_module, "emit_notice_event", emit), mock.patch.object(
            tasks_module.transaction, "atomic", new=_NoopAtomic()
        ), mock.patch(
            "services.web.risk.notice_target.is_wecom_group_enabled", return_value=False
        ), mock.patch(
            "services.web.risk.notice_target.is_external_email_enabled", return_value=False
        ), mock.patch(
            "services.web.risk.notice_target.get_groups_by_ids", return_value=groups or []
        ):
            tasks_module._dispatch_one_instance(1, datetime.datetime.now())
        return emit

    def test_reminder_failure_does_not_advance_count(self):
        instance = self._instance(next_reminder_at=datetime.datetime(2020, 1, 1))
        emit = self._run(instance, emit_side_effect=RuntimeError("boom"))
        self.assertEqual(emit.call_count, 1)
        self.assertEqual(instance.reminder_sent_count, 0)
        instance.save.assert_not_called()

    def test_reminder_success_advances_count(self):
        instance = self._instance(next_reminder_at=datetime.datetime(2020, 1, 1))
        emit = self._run(instance)
        self.assertEqual(emit.call_count, 1)
        self.assertEqual(instance.reminder_sent_count, 1)
        instance.save.assert_called_once()

    def test_escalation_failure_does_not_mark_sent(self):
        group = NoticeGroup(
            group_id=1,
            group_name="esc",
            group_member=[{"type": "user", "value": "boss"}],
            notice_config=[{"msg_type": "mail"}],
            wecom_groups=[],
        )
        instance = self._instance(escalation_at=datetime.datetime(2020, 1, 1), escalation_user_group_id=1)
        emit = self._run(instance, emit_side_effect=RuntimeError("boom"), groups=[group])
        self.assertEqual(emit.call_count, 1)
        self.assertIsNone(instance.escalation_sent_at)
        instance.save.assert_not_called()

    def test_escalation_uses_snapshot_batches_and_channels(self):
        risk = self._risk()
        risk.notice_target_snapshot["escalation"] = [
            {
                "group_id": 2,
                "group_name": "esc",
                "members": [{"type": "user", "value": "boss"}],
                "channels": [{"msg_type": "rtx"}, {"msg_type": "mail"}],
                "wecom_groups": [],
            }
        ]
        instance = self._instance(escalation_at=datetime.datetime(2020, 1, 1), escalation_user_group_id=2)
        emit = self._run(instance, risk=risk)
        batch_channels = {batch["channel"] for batch in emit.call_args.kwargs["batches"]}
        self.assertEqual(batch_channels, {"rtx", "mail"})
        self.assertIsNotNone(instance.escalation_sent_at)

    def test_escalation_fallback_builds_batches_from_group_snapshot(self):
        group = NoticeGroup(
            group_id=2,
            group_name="esc",
            group_member=[{"type": "user", "value": "boss"}],
            notice_config=[{"msg_type": "rtx"}],
            wecom_groups=[],
        )
        risk = self._risk()
        instance = self._instance(escalation_at=datetime.datetime(2020, 1, 1), escalation_user_group_id=2)
        emit = self._run(instance, risk=risk, groups=[group])
        batch_channels = {batch["channel"] for batch in emit.call_args.kwargs["batches"]}
        self.assertEqual(batch_channels, {"rtx"})
        self.assertEqual(risk.notice_target_snapshot["escalation"][0]["group_id"], 2)
