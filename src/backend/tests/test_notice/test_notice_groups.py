# -*- coding: utf-8 -*-
import datetime
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from apps.notice.constants import NoticeChannel
from apps.notice.models import NoticeGroup
from apps.notice.parser import IgnoreMemberVariableParser
from apps.notice.serializers import (
    CreateNoticeGroupRequestSerializer,
    EditNoticeGroupSerializer,
    NoticeGroupInfoSerializer,
)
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
        with mock.patch("apps.notice.serializers.is_external_email_enabled", return_value=True):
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

    def test_risk_parser_filters_email_but_snapshot_keeps_it(self):
        group = NoticeGroup(
            group_id=1,
            group_name="mixed",
            group_member=[
                {"type": "user", "value": "bob"},
                {"type": "email", "value": "a@example.com"},
            ],
            notice_config=[{"msg_type": "mail"}],
            description="",
        )
        risk = SimpleNamespace(operator=["alice"])
        self.assertEqual(set(RiskNoticeParser(risk=risk).parse_groups([group])), {"bob"})
        snapshot = RiskNoticeParser(risk=risk).parse_groups_snapshot([group])
        self.assertEqual(set(snapshot[0]["group_member"]), {"bob", "a@example.com"})

    def test_email_only_group_detection(self):
        from apps.notice.utils import is_email_only_group

        self.assertTrue(is_email_only_group([{"type": "email", "value": "a@example.com"}]))
        self.assertFalse(
            is_email_only_group([{"type": "user", "value": "bob"}, {"type": "email", "value": "a@example.com"}])
        )
        self.assertFalse(is_email_only_group([]))
        self.assertFalse(is_email_only_group(["$OPERATOR"]))

    def test_external_email_switch_gates_email_members(self):
        """关闭外部邮箱开关时，新增/修改外部邮箱成员被拒绝；内部用户邮件能力不受影响。"""
        base = {"group_name": "synthetic_notice"}
        # 关闭开关：含外部邮箱成员被拒绝
        with mock.patch("apps.notice.serializers.is_external_email_enabled", return_value=False):
            serializer = EditNoticeGroupSerializer(
                data={
                    **base,
                    "group_member": [{"type": "email", "value": "a@example.com"}],
                    "notice_config": [{"msg_type": "mail"}],
                }
            )
            self.assertFalse(serializer.is_valid())
            self.assertIn("group_member", serializer.errors)

            # 关闭开关：仅含内部用户（邮件能力走内部用户，不属外部邮箱）仍可保存
            internal = EditNoticeGroupSerializer(
                data={
                    **base,
                    "group_member": [{"type": "user", "value": "alice"}],
                    "notice_config": [{"msg_type": "mail"}, {"msg_type": "rtx"}],
                }
            )
            self.assertTrue(internal.is_valid(), internal.errors)

            # 关闭开关：清理历史邮箱配置（组内不再含 email 成员）允许保存
            cleanup = EditNoticeGroupSerializer(
                data={
                    **base,
                    "group_member": [{"type": "user", "value": "alice"}],
                    "notice_config": [{"msg_type": "rtx"}],
                }
            )
            self.assertTrue(cleanup.is_valid(), cleanup.errors)

    def test_wecom_group_switch_and_bot_key_plaintext(self):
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
        with mock.patch("apps.notice.serializers.is_wecom_group_enabled", return_value=True):
            serializer = EditNoticeGroupSerializer(data=data)
            self.assertTrue(serializer.is_valid(), serializer.errors)
            # bot_key 明文存储，序列化器不再加密
            self.assertEqual(serializer.validated_data["wecom_groups"][0]["bot_key"], "secret")

    def test_channel_constraints_by_member_type(self):
        base = {"group_name": "synthetic_notice"}
        with mock.patch("apps.notice.serializers.is_wecom_group_enabled", return_value=True), mock.patch(
            "apps.notice.serializers.is_external_email_enabled", return_value=True
        ):
            # 仅含邮箱成员：渠道只能是 mail，不能声明其他个人渠道或绑定企微群
            ok = EditNoticeGroupSerializer(
                data={
                    **base,
                    "group_member": [{"type": "email", "value": "a@example.com"}],
                    "notice_config": [{"msg_type": "mail"}],
                }
            )
            self.assertTrue(ok.is_valid(), ok.errors)
            for bad_config, bad_wecom in (
                ([{"msg_type": "rtx"}], None),
                ([{"msg_type": "mail"}, {"msg_type": "rtx"}], None),
                ([{"msg_type": "mail"}], [{"chat_id": "chat-1", "bot_key": "secret"}]),
                ([], None),
            ):
                payload = {
                    **base,
                    "group_member": [{"type": "email", "value": "a@example.com"}],
                    "notice_config": bad_config,
                }
                if bad_wecom:
                    payload["wecom_groups"] = bad_wecom
                serializer = EditNoticeGroupSerializer(data=payload)
                self.assertFalse(serializer.is_valid())
                self.assertIn("notice_config", serializer.errors)

            # 混合成员（邮箱 + 内部用户）：渠道可混合选择，邮箱成员仅在邮件渠道投递
            mixed = EditNoticeGroupSerializer(
                data={
                    **base,
                    "group_member": [
                        {"type": "user", "value": "alice"},
                        {"type": "email", "value": "a@example.com"},
                    ],
                    "notice_config": [{"msg_type": "mail"}, {"msg_type": "rtx"}],
                }
            )
            self.assertTrue(mixed.is_valid(), mixed.errors)
            # 混合成员含内部用户时可绑定企微群
            mixed_wecom = EditNoticeGroupSerializer(
                data={
                    **base,
                    "group_member": [
                        {"type": "user", "value": "alice"},
                        {"type": "email", "value": "a@example.com"},
                    ],
                    "notice_config": [{"msg_type": "mail"}, {"msg_type": "wecom_group"}],
                    "wecom_groups": [{"chat_id": "chat-1", "bot_key": "secret"}],
                }
            )
            self.assertTrue(mixed_wecom.is_valid(), mixed_wecom.errors)

            # 非邮箱成员：渠道不限（个人渠道与企微群渠道均可）
            normal = EditNoticeGroupSerializer(
                data={
                    **base,
                    "group_member": [{"type": "user", "value": "alice"}],
                    "notice_config": [{"msg_type": "rtx"}, {"msg_type": "mail"}],
                }
            )
            self.assertTrue(normal.is_valid(), normal.errors)

            # 无成员：仅支持企业微信群通知，且必须绑定群
            group_only = EditNoticeGroupSerializer(
                data={
                    **base,
                    "group_member": [],
                    "notice_config": [{"msg_type": "wecom_group"}],
                    "wecom_groups": [{"chat_id": "chat-1", "bot_key": "secret"}],
                }
            )
            self.assertTrue(group_only.is_valid(), group_only.errors)
            for bad_config, bad_wecom, error_field in (
                ([{"msg_type": "wecom_group"}], None, "wecom_groups"),
                (
                    [{"msg_type": "wecom_group"}, {"msg_type": "mail"}],
                    [{"chat_id": "chat-1", "bot_key": "secret"}],
                    "notice_config",
                ),
                ([], None, "notice_config"),
            ):
                payload = {**base, "group_member": [], "notice_config": bad_config}
                if bad_wecom:
                    payload["wecom_groups"] = bad_wecom
                serializer = EditNoticeGroupSerializer(data=payload)
                self.assertFalse(serializer.is_valid())
                self.assertIn(error_field, serializer.errors)

    def test_create_wecom_group_only_without_group_member(self):
        # 创建通知组仅绑定企业微信群时，不校验、不要求 group_member
        payload = {
            "group_name": "synthetic_notice",
            "scene_id": 1,
            "notice_config": [{"msg_type": "wecom_group"}],
            "wecom_groups": [{"chat_id": "chat-1", "bot_key": "bot-key-1"}],
        }
        with mock.patch("apps.notice.serializers.is_wecom_group_enabled", return_value=True), mock.patch(
            "apps.notice.models.NoticeGroup.objects"
        ) as objects:
            objects.filter.return_value.exists.return_value = False
            create = CreateNoticeGroupRequestSerializer(data=payload)
            self.assertTrue(create.is_valid(), create.errors)
            self.assertNotIn("group_member", create.validated_data)
            # 绑群但未显式声明渠道时，会自动补齐 wecom_group 渠道
            self.assertIn("wecom_group", {c["msg_type"] for c in create.validated_data["notice_config"]})
            # 编辑序列化器同样接受缺省成员
            edit = EditNoticeGroupSerializer(data={k: v for k, v in payload.items() if k != "scene_id"})
            self.assertTrue(edit.is_valid(), edit.errors)

    def test_bot_key_plaintext_display_and_audit(self):
        group = NoticeGroup(
            group_id=1,
            group_name="group",
            group_member=[],
            notice_config=[],
            wecom_groups=[{"chat_id": "chat-1", "bot_key": "secret"}],
        )
        # bot_key 明文存储、明文回显，不再按权限打码
        data = NoticeGroupInfoSerializer(group).data
        self.assertEqual(data["wecom_groups"][0]["bot_key"], "secret")
        self.assertFalse(data["wecom_groups"][0]["use_default_bot_key"])

        # bot_key 已移出审计脱敏名单，按原文记录；其它密钥字段仍脱敏
        request_data = {
            "wecom_groups": [{"chat_id": "chat-1", "bot_key": "secret"}],
            "password": "p@ss",
        }
        masked = mask_sensitive_data(request_data)
        self.assertEqual(masked["wecom_groups"][0]["bot_key"], "secret")
        self.assertEqual(masked["password"], "******")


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

    def test_strategy_template_allows_strategy_event_fields(self):
        from services.web.strategy_v2.notice_config_validator import (
            validate_all_notice_configs,
        )

        templates = self._valid_templates()
        templates["rtx"]["body"] = "{{ event_data['用户名'] }} {{ event.username }} {{ event_data['user-name'] }}"
        config = {"mode": "custom", "templates": templates}
        strategy_data = {
            "event_data_field_configs": [
                {"field_name": "用户名"},
                {"field_name": "username"},
                {"field_name": "user-name"},
            ],
            "event_evidence_field_configs": [],
        }
        validate_all_notice_configs([{"notice_template_config": config}], [], strategy_data=strategy_data)
        templates["rtx"]["body"] = "{{ event_data['unknown'] }}"
        with self.assertRaises(NoticeConfigError):
            validate_all_notice_configs([{"notice_template_config": config}], [], strategy_data=strategy_data)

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
                        "wecom_groups": [{"chat_id": "chat-1", "bot_key": "bot-key-1"}],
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

    def test_scene_strategy_processor_snapshot_with_empty_operator_is_rebuilt(self):
        # 建单时 current_operator 为空 → 快照成员展开为空，但原始模板 raw_members 保留 role token；
        # NewRisk 后按最新 current_operator 重建，处理人批次非空。
        risk = _notice_risk(current_operator=[], operator=["alice"])
        fake_resource = SimpleNamespace(user_manage=SimpleNamespace(retrieve_leader=lambda id: f"leader-{id}"))
        with mock.patch("services.web.risk.notice_target.resource", fake_resource):
            snapshot = build_target_snapshot(
                processor=[_notice_group(1, [{"type": "role", "value": "责任人"}])],
                follower=[_notice_group(2, [{"type": "user", "value": "fan"}], channels=["mail"])],
                risk=risk,
                operators=[],
            )
        self.assertEqual(snapshot["processor"][0]["members"], [])
        self.assertEqual(snapshot["processor"][0]["raw_members"], [{"type": "role", "value": "责任人"}])
        risk.notice_target_snapshot = snapshot
        risk.current_operator = ["bob"]
        self.assertTrue(sync_processor_snapshot(risk))
        values = [item["value"] for item in risk.notice_target_snapshot["processor"][0]["members"]]
        self.assertEqual(values, ["bob"])
        # 批次：处理人 + 关注人（含处理人同人时去重）
        with mock.patch("services.web.risk.notice_target.is_wecom_group_enabled", return_value=False), mock.patch(
            "services.web.risk.notice_target.is_external_email_enabled", return_value=False
        ):
            batches = build_notice_batches(risk, ["processor", "follower"], operators=["bob"])
        by_channel = {batch["channel"]: batch for batch in batches}
        self.assertEqual(set(by_channel), {"mail"})
        self.assertEqual(by_channel["mail"]["receivers"], ["bob", "fan"])

    def test_build_notice_batches_falls_back_when_snapshot_members_empty(self):
        risk = _notice_risk(
            current_operator=["bob"],
            notice_target_snapshot={
                "processor": [
                    {
                        "group_id": 1,
                        "members": [],
                        "raw_members": [{"type": "role", "value": "责任人"}],
                        "channels": [{"msg_type": "mail"}],
                    }
                ]
            },
        )
        batches = self._build(risk)
        self.assertEqual(batches[0]["receivers"], ["bob"])

    def test_transfer_operator_replaces_explicit_user_with_new_operator(self):
        # 处理组显式指定 A，转单给 B 后 current_operator=B，催单/升级应发给 B 而非 A。
        risk = _notice_risk(current_operator=["bob"])
        risk.notice_target_snapshot = {
            "processor": [
                {
                    "group_id": 1,
                    "members": [{"type": "user", "value": "alice"}],
                    "raw_members": [{"type": "user", "value": "alice"}],
                    "channels": [{"msg_type": "mail"}],
                }
            ]
        }
        self.assertTrue(sync_processor_snapshot(risk, operators=["bob"]))
        values = [item["value"] for item in risk.notice_target_snapshot["processor"][0]["members"]]
        self.assertEqual(values, ["bob"])
        # 发送期：催单批次收件人应为当前处理人 bob，而非显式成员 alice
        batches = self._build(risk, "processor", operators=["bob"])
        self.assertEqual(batches[0]["receivers"], ["bob"])

    def test_transfer_operator_replaces_email_member_with_new_operator(self):
        # 处理组含 email 成员，转单给 B 后，email 也替换为当前处理人 B（处理人通知对象统一为当前处理人）
        risk = _notice_risk(current_operator=["bob"])
        risk.notice_target_snapshot = {
            "processor": [
                {
                    "group_id": 1,
                    "members": [{"type": "email", "value": "a@example.com"}],
                    "raw_members": [{"type": "email", "value": "a@example.com"}],
                    "channels": [{"msg_type": "mail"}],
                }
            ]
        }
        self.assertTrue(sync_processor_snapshot(risk, operators=["bob"]))
        values = [item["value"] for item in risk.notice_target_snapshot["processor"][0]["members"]]
        self.assertEqual(values, ["bob"])
        batches = self._build(risk, "processor", operators=["bob"])
        self.assertEqual(batches[0]["receivers"], ["bob"])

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
        # 显式 user「keep」视为处理人，转单后替换为当前处理人 bob；责任人上级展开为 leader-bob
        self.assertEqual(set(values), {"bob", "leader-bob"})

    def test_multi_role_batches_dedupe_processor_over_follower(self):
        risk = _notice_risk(
            current_operator=["alice"],
            notice_target_snapshot={
                "processor": [
                    {
                        "group_id": 1,
                        "members": [{"type": "user", "value": "alice"}],
                        "channels": [{"msg_type": "rtx"}, {"msg_type": "mail"}],
                        "wecom_groups": [{"chat_id": "chat-1", "bot_key": "b1"}],
                    }
                ],
                "follower": [
                    {
                        "group_id": 2,
                        "members": [
                            {"type": "user", "value": "alice"},
                            {"type": "user", "value": "carol"},
                        ],
                        "channels": [{"msg_type": "rtx"}, {"msg_type": "mail"}],
                        "wecom_groups": [
                            {"chat_id": "chat-1", "bot_key": "b1"},
                            {"chat_id": "chat-2", "bot_key": "b2"},
                        ],
                    }
                ],
            },
        )
        with mock.patch("services.web.risk.notice_target.is_wecom_group_enabled", return_value=True), mock.patch(
            "services.web.risk.notice_target.is_external_email_enabled", return_value=False
        ):
            batches = build_notice_batches(risk, ["processor", "follower"])
        by_channel = {batch["channel"]: batch for batch in batches}
        self.assertEqual(by_channel["rtx"]["receivers"], ["alice", "carol"])
        self.assertEqual(by_channel["mail"]["receivers"], ["alice", "carol"])
        chat_ids = [item["chat_id"] for item in by_channel["wecom_group"]["receivers"]]
        self.assertEqual(chat_ids, ["chat-1", "chat-2"])

    def test_channel_members_not_cross_combined_between_groups(self):
        # 甲组只有 A 且仅邮件，乙组只有 B 且仅短信：邮件只发 A，短信只发 B，不交叉。
        risk = _notice_risk(
            current_operator=["a", "b"],
            notice_target_snapshot={
                "processor": [
                    {
                        "group_id": 1,
                        "members": [{"type": "user", "value": "a"}],
                        "channels": [{"msg_type": "mail"}],
                    },
                    {
                        "group_id": 2,
                        "members": [{"type": "user", "value": "b"}],
                        "channels": [{"msg_type": "sms"}],
                    },
                ]
            },
        )
        batches = self._build(risk, "processor")
        by_channel = {batch["channel"]: batch for batch in batches}
        self.assertEqual(set(by_channel), {"mail", "sms"})
        self.assertEqual(by_channel["mail"]["receivers"], ["a"])
        self.assertEqual(by_channel["sms"]["receivers"], ["b"])

    def test_same_person_same_channel_deduped_across_groups(self):
        # 同一人在两个组都声明邮件渠道：邮件批次只保留一份，不重复发送。
        risk = _notice_risk(
            current_operator=["a"],
            notice_target_snapshot={
                "processor": [
                    {
                        "group_id": 1,
                        "members": [{"type": "user", "value": "a"}],
                        "channels": [{"msg_type": "mail"}],
                    },
                    {
                        "group_id": 2,
                        "members": [{"type": "user", "value": "a"}],
                        "channels": [{"msg_type": "mail"}, {"msg_type": "sms"}],
                    },
                ]
            },
        )
        batches = self._build(risk, "processor")
        by_channel = {batch["channel"]: batch for batch in batches}
        self.assertEqual(set(by_channel), {"mail", "sms"})
        self.assertEqual(by_channel["mail"]["receivers"], ["a"])
        self.assertEqual(by_channel["sms"]["receivers"], ["a"])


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


class DeadlineDefaultResolutionTests(SimpleTestCase):
    """时限启用时 value_type=fixed/field，空/非正整数/字段取不到回退默认值（7 天 / 1 天 7 次 / 升级 14 天）。"""

    def test_duration_falls_back_to_seven_days(self):
        for raw in (
            None,
            "",
            "abc",
            0,
            -3,
            {"value": None, "unit": "day"},
            {"value": 0, "unit": "day"},
            {"value": -1, "unit": "day"},
            {"value": "x", "unit": "day"},
            {"value": 5, "unit": "week"},
            {"value_type": "field", "token": "deadline_days", "unit": "day"},
        ):
            with self.subTest(raw=raw):
                resolved = deadline_module._resolve_duration({"duration": raw})
                self.assertEqual(resolved, {"value": 7, "unit": "day"})

    def test_duration_keeps_valid_positive_int(self):
        self.assertEqual(
            deadline_module._resolve_duration({"duration": {"value": 3, "unit": "hour"}}), {"value": 3, "unit": "hour"}
        )
        self.assertEqual(
            deadline_module._resolve_duration({"duration": {"value": 2, "unit": "day"}}), {"value": 2, "unit": "day"}
        )

    def test_reminder_falls_back_to_every_day_seven_times(self):
        for raw in (
            None,
            {"interval": "", "unit": "day"},
            {"interval": 0, "unit": "day"},
            {"interval": "abc", "unit": "day"},
            {"interval": 1, "unit": "week"},
            {"value_type": "field", "token": "reminder_interval", "unit": "day"},
        ):
            with self.subTest(raw=raw):
                resolved = deadline_module._resolve_reminder({"reminder": raw})
                self.assertEqual(resolved, {"interval": 1, "unit": "day", "max_count": 7})

    def test_reminder_max_count_invalid_falls_back_and_unlimited_kept(self):
        resolved = deadline_module._resolve_reminder({"reminder": {"interval": 2, "unit": "hour", "max_count": "abc"}})
        self.assertEqual(resolved, {"interval": 2, "unit": "hour", "max_count": 7})
        unlimited = deadline_module._resolve_reminder({"reminder": {"interval": 2, "unit": "hour", "unlimited": True}})
        self.assertEqual(unlimited, {"interval": 2, "unit": "hour", "max_count": None})

    def test_escalation_delay_falls_back_to_fourteen_days_when_enabled(self):
        resolved = deadline_module._resolve_escalation(
            {"escalation": {"enabled": True, "delay": "", "unit": "day", "user_group_id": 3}}
        )
        self.assertEqual(
            resolved,
            {"enabled": True, "delay": 14, "unit": "day", "user_group_id": 3},
        )
        disabled = deadline_module._resolve_escalation(
            {"escalation": {"enabled": False, "delay": 14, "unit": "day", "user_group_id": 3}}
        )
        self.assertEqual(disabled, {})

    def test_field_value_type_resolves_event_fields(self):
        context = {"event": {"deadline_days": "5", "escalation_days": "10"}}
        resolved = deadline_module._resolve_duration(
            {"duration": {"value_type": "field", "token": "deadline_days", "unit": "day"}}, context
        )
        self.assertEqual(resolved, {"value": 5, "unit": "day"})
        escalation = deadline_module._resolve_escalation(
            {
                "escalation": {
                    "enabled": True,
                    "value_type": "field",
                    "token": "event.escalation_days",
                    "unit": "day",
                    "user_group_id": 3,
                }
            },
            context,
        )
        self.assertEqual(escalation, {"enabled": True, "delay": 10, "unit": "day", "user_group_id": 3})

    def test_field_empty_or_invalid_falls_back_to_default(self):
        context = {"event": {"deadline_days": "", "bad": "abc", "zero": "0"}}
        for token in ("deadline_days", "bad", "zero", "not_exists"):
            with self.subTest(token=token):
                resolved = deadline_module._resolve_duration(
                    {"duration": {"value_type": "field", "token": token, "unit": "day"}}, context
                )
                self.assertEqual(resolved, {"value": 7, "unit": "day"})

    def test_render_deadline_config_freezes_field_to_fixed(self):
        config = {
            "enabled": True,
            "duration": {"value_type": "field", "token": "deadline_days", "unit": "day"},
            "reminder": {"value_type": "field", "token": "reminder_interval", "unit": "day", "max_count": 7},
            "escalation": {
                "enabled": True,
                "value_type": "field",
                "token": "escalation_days",
                "unit": "day",
                "user_group_id": 3,
            },
        }
        context = {"event": {"deadline_days": "5", "reminder_interval": "2", "escalation_days": "10"}}
        rendered = deadline_module.render_deadline_config(config, context)
        self.assertEqual(
            rendered["duration"],
            {"value_type": "fixed", "token": "deadline_days", "value": 5, "unit": "day"},
        )
        self.assertEqual(rendered["reminder"]["value_type"], "fixed")
        self.assertEqual(rendered["reminder"]["interval"], 2)
        self.assertEqual(rendered["escalation"]["delay"], 10)
        # 字段缺失时用全局默认固化，且不再依赖事件上下文即可解析
        missing = deadline_module.render_deadline_config(config, {"event": {}})
        self.assertEqual(missing["duration"]["value"], 7)
        resolved = deadline_module.resolve_deadline_config(config, risk=None)
        self.assertEqual(resolved["duration"], {"value": 7, "unit": "day"})

    def test_reminder_max_count_field_resolves_and_falls_back(self):
        context = {"event": {"max_remind": "3", "bad": "abc", "zero": "0"}}
        # 事件字段可用
        resolved = deadline_module._resolve_reminder(
            {
                "reminder": {
                    "interval": 1,
                    "unit": "day",
                    "max_count": {"value_type": "field", "token": "max_remind"},
                }
            },
            context,
        )
        self.assertEqual(resolved, {"interval": 1, "unit": "day", "max_count": 3})
        # 字段空/非法/缺失回退默认 7 次
        for token in ("bad", "zero", "not_exists"):
            with self.subTest(token=token):
                resolved = deadline_module._resolve_reminder(
                    {
                        "reminder": {
                            "interval": 1,
                            "unit": "day",
                            "max_count": {"value_type": "field", "token": token},
                        }
                    },
                    context,
                )
                self.assertEqual(resolved["max_count"], 7)
        # 固定 dict 与旧正整数均兼容
        fixed = deadline_module._resolve_reminder(
            {"reminder": {"interval": 1, "unit": "day", "max_count": {"value_type": "fixed", "value": 5}}}
        )
        self.assertEqual(fixed["max_count"], 5)
        legacy = deadline_module._resolve_reminder({"reminder": {"interval": 1, "unit": "day", "max_count": 4}})
        self.assertEqual(legacy["max_count"], 4)

    def test_render_deadline_config_freezes_max_count_field(self):
        config = {
            "enabled": True,
            "duration": {"value": 7, "unit": "day"},
            "reminder": {
                "interval": 1,
                "unit": "day",
                "max_count": {"value_type": "field", "token": "max_remind"},
            },
        }
        context = {"event": {"max_remind": "3"}}
        rendered = deadline_module.render_deadline_config(config, context)
        self.assertEqual(
            rendered["reminder"]["max_count"],
            {"value_type": "fixed", "token": "max_remind", "value": 3},
        )
        # 字段缺失时固化默认 7 次，且不再依赖事件上下文
        missing = deadline_module.render_deadline_config(config, {"event": {}})
        self.assertEqual(missing["reminder"]["max_count"]["value"], 7)
        self.assertEqual(
            deadline_module.resolve_deadline_config(config, risk=None)["reminder"]["max_count"],
            7,
        )

    def test_validate_deadline_config_value_type_field(self):
        # field 合法：token 必填（含 max_count 独立字段引用）
        validate_deadline_config(
            {
                "enabled": True,
                "duration": {"value_type": "field", "token": "deadline_days", "unit": "day"},
                "reminder": {
                    "value_type": "field",
                    "token": "remind_days",
                    "unit": "day",
                    "max_count": {"value_type": "field", "token": "max_remind"},
                },
                "escalation": {
                    "enabled": True,
                    "value_type": "field",
                    "token": "esc_days",
                    "unit": "day",
                    "user_group_id": 3,
                },
            }
        )
        for bad in (
            {"value_type": "field", "unit": "day"},  # 缺 token
            {"value_type": "unknown", "value": 7, "unit": "day"},  # 非法 value_type
        ):
            with self.subTest(bad=bad), self.assertRaises(NoticeConfigError):
                validate_deadline_config({"enabled": True, "duration": bad})
        for bad_max_count in (
            {"value_type": "field"},  # 缺 token
            {"value_type": "fixed", "value": 0},  # 非正整数
            {"value_type": "unknown", "value": 3},  # 非法 value_type
            True,  # bool
        ):
            with self.subTest(bad_max_count=bad_max_count), self.assertRaises(NoticeConfigError):
                validate_deadline_config(
                    {
                        "enabled": True,
                        "duration": {"value": 7, "unit": "day"},
                        "reminder": {"interval": 1, "unit": "day", "max_count": bad_max_count},
                    }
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


class EscalationSnapshotTests(SimpleTestCase):
    """升级组快照：建单固化（保留 role 模板）→ 升级发送按最新处理人重建。"""

    def test_escalation_group_keeps_role_template_and_sends_channels(self):
        from apps.notice.models import NoticeGroup
        from services.web.risk.notice_target import (
            build_notice_batches,
            build_target_snapshot,
        )

        risk = SimpleNamespace(
            risk_id="risk-1",
            scene_id=1,
            operator=["alice"],
            current_operator=[],
            notice_target_snapshot={},
        )
        group = NoticeGroup(
            group_id=9,
            group_name="esc",
            group_member=[{"type": "role", "value": "责任人"}],
            notice_config=[{"msg_type": "rtx"}, {"msg_type": "mail"}],
            wecom_groups=[{"chat_id": "chat-1", "bot_key": "b1"}],
        )
        snapshot = build_target_snapshot(escalation=[group], risk=risk, operators=["alice"])
        risk.notice_target_snapshot = snapshot
        self.assertEqual(snapshot["escalation"][0]["raw_members"], [{"type": "role", "value": "责任人"}])
        self.assertEqual(snapshot["escalation"][0]["members"], [{"type": "user", "value": "alice"}])
        # 处理人变更为 bob 后，升级批次按最新处理人重建并保留 rtx/mail/wecom_group 渠道
        with mock.patch("services.web.risk.notice_target.is_wecom_group_enabled", return_value=True), mock.patch(
            "services.web.risk.notice_target.is_external_email_enabled", return_value=False
        ):
            batches = build_notice_batches(risk, "escalation", operators=["bob"])
        by_channel = {batch["channel"]: batch for batch in batches}
        self.assertEqual(set(by_channel), {"rtx", "mail", "wecom_group"})
        self.assertEqual(by_channel["rtx"]["receivers"], ["bob"])
        self.assertEqual(by_channel["mail"]["receivers"], ["bob"])
        self.assertEqual(by_channel["wecom_group"]["receivers"][0]["chat_id"], "chat-1")


class NoticeLifecycleTests(SimpleTestCase):
    """sync_notice_lifecycle：事件角色映射、处理人上下文取新旧值、多角色批次。"""

    def _risk(self, **kwargs):
        defaults = {
            "risk_id": "risk-1",
            "scene_id": 1,
            "is_deleted": False,
            "status": "await_deal",
            "risk_label": "normal",
            "current_operator": ["bob"],
            "operator": ["alice"],
            "confirmer": [],
            "notice_group_snapshot": [],
            "notice_users": ["fan"],
            "last_history": None,
            "save": mock.Mock(),
            "notice_target_snapshot": {
                "processor": [
                    {
                        "group_id": 1,
                        "group_name": "g",
                        "members": [],
                        "raw_members": [{"type": "role", "value": "责任人"}],
                        "channels": [{"msg_type": "mail"}],
                        "wecom_groups": [],
                    }
                ],
                "follower": [
                    {
                        "group_id": 2,
                        "group_name": "f",
                        "members": [{"type": "user", "value": "fan"}],
                        "raw_members": [{"type": "user", "value": "fan"}],
                        "channels": [{"msg_type": "mail"}],
                        "wecom_groups": [],
                    }
                ],
            },
        }
        defaults.update(kwargs)
        return SimpleNamespace(**defaults)

    def _make_handler(self, cls_name, risk, before_clear=None, event_type=None, close_reason=None):
        handler = type(
            cls_name,
            (),
            {
                "risk": risk,
                "close_reason": close_reason,
                "_notice_operators_before_clear": before_clear,
            },
        )()
        # 复用真实方法实现：绑定自 RiskFlowBaseHandler
        from services.web.risk.handlers.ticket import RiskFlowBaseHandler

        handler.sync_notice_lifecycle = RiskFlowBaseHandler.sync_notice_lifecycle.__get__(handler)
        handler._emit_notice_event = RiskFlowBaseHandler._emit_notice_event.__get__(handler)
        handler._resolve_notice_operators = RiskFlowBaseHandler._resolve_notice_operators.__get__(handler)
        handler.get_notice_roles = RiskFlowBaseHandler.get_notice_roles.__get__(handler)
        handler.get_notice_event_type = RiskFlowBaseHandler.get_notice_event_type.__get__(handler)
        handler._enters_await_process = RiskFlowBaseHandler._enters_await_process.__get__(handler)
        handler.get_notice_source_id = RiskFlowBaseHandler.get_notice_source_id.__get__(handler)
        return handler

    def test_trans_operator_uses_new_operator_and_both_roles(self):
        # 转单：使用更新后 current_operator 重建处理人快照，并同时发送处理人 + 关注人
        risk = self._risk(current_operator=["bob"])
        handler = self._make_handler("TransOperator", risk, before_clear=["alice"])
        emit = mock.Mock()
        with mock.patch("apps.notice.send_service.emit_notice_event", emit), mock.patch(
            "services.web.risk.deadline.start_deadline"
        ), mock.patch("services.web.risk.deadline.get_current_cycle_no", return_value=1), mock.patch(
            "services.web.risk.notice_target.is_wecom_group_enabled", return_value=False
        ), mock.patch(
            "services.web.risk.notice_target.is_external_email_enabled", return_value=False
        ):
            handler.sync_notice_lifecycle()
        self.assertEqual(risk.notice_target_snapshot["processor"][0]["members"], [{"type": "user", "value": "bob"}])
        batches = emit.call_args.kwargs["batches"]
        receivers = [r for b in batches if b["channel"] == "mail" for r in b["receivers"]]
        self.assertIn("bob", receivers)
        self.assertIn("fan", receivers)

    def test_close_risk_uses_before_clear_operators_and_follower(self):
        # 关单：current_operator 已清空，使用清空前处理人；同时发关注人
        risk = self._risk(status="closed", current_operator=[])
        handler = self._make_handler("CloseRisk", risk, before_clear=["alice"], close_reason="manual_close")
        emit = mock.Mock()
        with mock.patch("apps.notice.send_service.emit_notice_event", emit), mock.patch(
            "services.web.risk.deadline.stop_deadline"
        ), mock.patch("services.web.risk.deadline.get_current_cycle_no", return_value=1), mock.patch(
            "services.web.risk.notice_target.is_wecom_group_enabled", return_value=False
        ), mock.patch(
            "services.web.risk.notice_target.is_external_email_enabled", return_value=False
        ):
            handler.sync_notice_lifecycle()
        self.assertEqual(emit.call_args.kwargs["event_type"], "close_misreport")
        batches = emit.call_args.kwargs["batches"]
        receivers = [r for b in batches if b["channel"] == "mail" for r in b["receivers"]]
        self.assertEqual(receivers, ["alice", "fan"])
        # 不应用空 current_operator 覆盖 processor 快照
        self.assertEqual(risk.notice_target_snapshot["processor"][0]["members"], [{"type": "user", "value": "alice"}])

    def test_auto_close_does_not_emit_notice(self):
        risk = self._risk(status="closed", current_operator=[])
        handler = self._make_handler("CloseRisk", risk, before_clear=["alice"], close_reason="auto_close")
        emit = mock.Mock()
        with mock.patch("apps.notice.send_service.emit_notice_event", emit), mock.patch(
            "services.web.risk.deadline.stop_deadline"
        ), mock.patch("services.web.risk.deadline.get_current_cycle_no", return_value=1):
            handler.sync_notice_lifecycle()
        emit.assert_not_called()

    def test_confirm_event_only_confirmer(self):
        risk = self._risk(status="await_deal", confirmer=["carol"])
        handler = type("Dummy", (), {"risk": risk})()
        from services.web.risk.handlers.ticket import RiskFlowBaseHandler

        handler.get_notice_roles = RiskFlowBaseHandler.get_notice_roles.__get__(handler)
        self.assertEqual(handler.get_notice_roles("confirm"), ["confirmer"])
        self.assertEqual(handler.get_notice_roles("overdue"), ["processor"])
        self.assertEqual(handler.get_notice_roles("escalate"), ["processor"])
        self.assertEqual(handler.get_notice_roles("risk_process"), ["processor", "follower"])
        self.assertEqual(handler.get_notice_roles("close_misreport"), ["processor", "follower"])
        self.assertEqual(handler.get_notice_roles("package_failed"), ["processor", "follower"])

    def _assert_lifecycle_emit(self, handler, *, emitted, event_type=None):
        emit = mock.Mock()
        with mock.patch("apps.notice.send_service.emit_notice_event", emit), mock.patch(
            "services.web.risk.deadline.start_deadline"
        ), mock.patch("services.web.risk.deadline.stop_deadline"), mock.patch(
            "services.web.risk.deadline.get_current_cycle_no", return_value=1
        ), mock.patch(
            "services.web.risk.notice_target.is_wecom_group_enabled", return_value=False
        ), mock.patch(
            "services.web.risk.notice_target.is_external_email_enabled", return_value=False
        ):
            handler.sync_notice_lifecycle()
        if not emitted:
            emit.assert_not_called()
            return
        self.assertEqual(emit.call_args.kwargs["event_type"], event_type)
        return emit

    def test_new_risk_emits_only_when_lands_await_process(self):
        # 无套餐落点待处理：发风险处理通知
        self._assert_lifecycle_emit(
            self._make_handler("NewRisk", self._risk(status="await_deal")), emitted=True, event_type="risk_process"
        )
        # 有套餐流向自动处理/审批中：无人工处理动作，不发
        self._assert_lifecycle_emit(
            self._make_handler("NewRisk", self._risk(status="auto_process", current_operator=[])), emitted=False
        )
        self._assert_lifecycle_emit(
            self._make_handler("NewRisk", self._risk(status="for_approve", current_operator=[])), emitted=False
        )

    def test_auto_process_does_not_emit_risk_process_from_sync_lifecycle(self):
        # AutoProcess 的待处理通知在 post_process 中发出，需排在 package_failed 之后
        self._assert_lifecycle_emit(
            self._make_handler("AutoProcess", self._risk(status="await_deal", current_operator=["bob"])), emitted=False
        )
        # 套餐执行中（状态刷新轮询）：不发
        self._assert_lifecycle_emit(
            self._make_handler("AutoProcess", self._risk(status="auto_process", current_operator=[])), emitted=False
        )

    def test_auto_process_failure_emits_package_failed_before_risk_process(self):
        from services.web.risk.handlers.ticket import AutoProcess

        risk = self._risk(
            status="await_deal",
            current_operator=["bob"],
            last_history=SimpleNamespace(id=88),
            risk_label="normal",
        )
        calls = []
        handler = type(
            "AutoProcess",
            (),
            {
                "risk": risk,
                "operator": "admin",
                "rule": SimpleNamespace(auto_close_risk=False),
                "get_auto_close_risk": lambda self, pa_config=None: False,
                "_enters_await_process": lambda self: True,
                "_emit_package_failed": lambda self: calls.append("package_failed"),
                "_emit_notice_event": lambda self, event_type: calls.append(event_type),
            },
        )()
        AutoProcess.post_process(handler, {"status": {"state": "FAILED"}})
        self.assertEqual(calls, ["package_failed", "risk_process"])

    def test_for_approve_emits_only_on_reject(self):
        # 审批通过流转自动处理 / 审批中轮询：不发
        self._assert_lifecycle_emit(
            self._make_handler("ForApprove", self._risk(status="auto_process", current_operator=[])), emitted=False
        )
        self._assert_lifecycle_emit(
            self._make_handler("ForApprove", self._risk(status="for_approve", current_operator=[])), emitted=False
        )
        # 审批不通过/单据异常落点待处理：发
        self._assert_lifecycle_emit(
            self._make_handler("ForApprove", self._risk(status="await_deal")), emitted=True, event_type="risk_process"
        )

    def test_operate_failed_emits_risk_process(self):
        # 自动处理异常落点恒为待处理：发风险处理通知
        self._assert_lifecycle_emit(
            self._make_handler("OperateFailed", self._risk(status="await_deal")),
            emitted=True,
            event_type="risk_process",
        )


class DispatchOneInstanceTests(SimpleTestCase):
    def _risk(self):
        return SimpleNamespace(
            risk_id="risk-1",
            scene_id=1,
            is_deleted=False,
            current_operator=[],
            operator=[],
            confirmer=[],
            notice_group_snapshot=[],
            notice_users=[],
            save=mock.Mock(),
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
        risk.save.assert_called()


class DeadlineDispatchScanTests(SimpleTestCase):
    """到期实例扫描：先按到期条件过滤，再按 ID 游标分批，避免固定取前 N 条漏扫后面的到期实例。"""

    def test_cursor_iteration_does_not_skip_instances_beyond_first_batch(self):
        # 模拟 201 条到期实例：旧逻辑固定取前 200 条会漏掉第 201 条；游标分批应全部遍历。
        all_ids = list(range(1, 202))
        from services.web.risk import tasks as t

        # 直接验证游标遍历：_iter_due_deadline_instance_ids 依赖 DB，这里用 mock 的 _due_deadline_instances
        collected = []
        with mock.patch.object(
            t,
            "_due_deadline_instances",
            return_value=_IterableQueryset(all_ids, page_size=t.DISPATCH_INSTANCE_BATCH_SIZE),
        ):
            collected = list(t._iter_due_deadline_instance_ids(datetime.datetime(2020, 1, 1)))
        self.assertEqual(collected, all_ids)
        self.assertEqual(len(collected), 201)


class _IterableQueryset:
    """按 id__gt 游标 + 分页模拟的假 QuerySet，用于验证游标遍历不遗漏。"""

    def __init__(self, ids, page_size):
        self._ids = list(ids)
        self._page_size = page_size

    def filter(self, **kwargs):
        gt = kwargs.get("id__gt", 0)
        filtered = [i for i in self._ids if i > gt]
        return _IterableQueryset(filtered, self._page_size)

    def order_by(self, *args):
        return self

    def values_list(self, *args, **kwargs):
        return list(self._ids[: self._page_size])


class NoticeGroupReferenceOrderingTests(SimpleTestCase):
    """通知组列表按引用数 reference_count 排序。"""

    def _group(self, group_id):
        return NoticeGroup(group_id=group_id, group_name=f"g{group_id}", group_member=[], notice_config=[])

    def test_order_by_reference_count_ascending(self):
        from apps.notice.resources import ListNoticeGroup

        groups = [self._group(1), self._group(2), self._group(3)]
        ref_map = {1: [{"resource_id": 11}], 2: [{"resource_id": 21}, {"resource_id": 22}], 3: []}
        captured = {}

        class _QS:
            def __iter__(self):
                return iter(groups)

            def none(self):
                return self

            def filter(self, **kwargs):
                captured["filter_ids"] = list(kwargs.get("group_id__in", []))
                return self

            def order_by(self, *args):
                captured["order_by"] = args
                return self

        with mock.patch(
            "apps.notice.resources.get_group_references_map",
            return_value={gid: ref_map.get(gid, []) for gid in (1, 2, 3)},
        ):
            ListNoticeGroup._order_by_reference_count(_QS(), descending=False)
        # 按引用数升序：3(0) -> 1(1) -> 2(2)，filter 的 group_id__in 顺序反映排序结果
        self.assertEqual(captured["filter_ids"], [3, 1, 2])


class NoticeGroupReferenceIdTests(SimpleTestCase):
    """get_group_references 返回策略 ID（resource_id）。"""

    def test_references_include_resource_id(self):
        from apps.notice.utils import get_group_references_map

        # 模拟三张引用表的 values_list 返回 (strategy_id, *json_fields)
        def _rows(values):
            obj = SimpleNamespace()
            obj.filter = lambda *a, **kw: obj
            obj.order_by = lambda *a, **kw: obj
            obj.values_list = lambda *a, **kw: list(values)
            return obj

        fake_rule_qs = _rows([(11, [1], [])])  # StrategyRule: strategy 11 的 processor 引用组 1
        fake_dispatch_qs = _rows([])
        fake_strategy_row = SimpleNamespace(strategy_id=11, strategy_name="s1")

        # Strategy.objects 需要支持：values_list 收集 ID，以及 filter().only() 迭代对象
        class _StrategyObjects:
            def filter(self, *a, **kw):
                if "strategy_id__in" in kw:
                    return _OnlyIterable([fake_strategy_row])
                return self

            def order_by(self, *a, **kw):
                return self

            def values_list(self, *a, **kw):
                return []

        class _OnlyIterable:
            def __init__(self, items):
                self._items = items

            def only(self, *a):
                return self

            def __iter__(self):
                return iter(self._items)

        with mock.patch("services.web.strategy_v2.models.StrategyRule.objects", new=fake_rule_qs), mock.patch(
            "services.web.strategy_v2.models.DispatchRule.objects", new=fake_dispatch_qs
        ), mock.patch("services.web.strategy_v2.models.Strategy.objects", new=_StrategyObjects()):
            refs = get_group_references_map([1])
        self.assertEqual(
            refs[1],
            [{"resource_type": "strategy", "resource_id": 11, "resource_name": "s1"}],
        )
