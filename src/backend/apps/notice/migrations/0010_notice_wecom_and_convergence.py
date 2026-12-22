# -*- coding: utf-8 -*-
"""
包含：
- 通知组扩展：wecom_groups（群聊绑定）、is_system（系统组标记）
- 消息收敛规则表 notice_convergence_rule
- 持久化收敛窗口表 notice_convergence_bucket
- 平台通知模板表 notice_platform_template
- NoticeLogV2 扩 5 个字段（event_type / original_receivers / converge_status / is_test / dedup_key）
- 数据迁移：group_member 结构升级（仅改构造、不改成员内容）+ 存量系统组对账 + 内置管理员组（group_id=1）补标 is_system

group_member 列类型不变（仍 JSONField），仅语义升级为带类型成员。
"""

import logging

import django.utils.timezone
from django.db import migrations, models

logger = logging.getLogger(__name__)

# 与 apps.notice.constants.MemberVariable / ADMIN_NOTICE_GROUP_ID / ResourceVisibilityType 保持一致
OPERATOR_VARIABLE = "$OPERATOR"
OPERATOR_LEADER_VARIABLE = "$OPERATOR_LEADER"
ROLE_OPERATOR = "责任人"
ROLE_OPERATOR_LEADER = "责任人上级"
ROLE_SCENE_ADMIN = "场景管理员"
SYSTEM_GROUP_DESCRIPTION_MARK = "系统自动创建"
NOTICE_GROUP_RESOURCE_TYPE = "notice_group"
# 内置管理员通知组（默认场景 system_default 绑定的组）额外标记为系统组
ADMIN_NOTICE_GROUP_ID = 1

EVENT_TYPE_CHOICES = [
    ("risk_process", "风险处理通知"),
    ("confirm", "风险确认通知"),
    ("overdue", "超时催单"),
    ("escalate", "风险升级"),
    ("close_misreport", "关闭/标记误报"),
    ("package_failed", "套餐执行失败"),
]
TEMPLATE_TYPE_CHOICES = EVENT_TYPE_CHOICES + [("convergence", "消息收敛")]
TEMPLATE_CHANNEL_CHOICES = [
    ("rtx", "企业微信"),
    ("mail", "邮件"),
    ("voice", "语音"),
    ("sms", "短信"),
]
NOTICE_CHANNEL_CHOICES = TEMPLATE_CHANNEL_CHOICES + [("wecom_group", "企业微信群")]
CONVERGE_STATUS_CHOICES = [("normal", "正常"), ("held", "收敛窗口暂扣"), ("summary", "收敛后的摘要行")]
CONVERGE_BUCKET_STATUS_CHOICES = [("active", "活跃"), ("sending", "出窗发送中"), ("failed", "失败")]


def _to_typed_member(member):
    """将单个成员值转换为带类型结构；已是 dict 则原样返回。"""
    if isinstance(member, dict):
        return member
    if member == OPERATOR_VARIABLE:
        return {"type": "role", "value": ROLE_OPERATOR}
    if member == OPERATOR_LEADER_VARIABLE:
        return {"type": "role", "value": ROLE_OPERATOR_LEADER}
    return {"type": "user", "value": member}


def forwards(apps, schema_editor):
    NoticeGroup = apps.get_model("notice", "NoticeGroup")

    # ---------- 第一步：group_member 结构升级（幂等，仅改构造，不改成员内容） ----------
    normalized = 0
    for group in NoticeGroup.objects.all():
        members = group.group_member or []
        new_members = [_to_typed_member(member) for member in members]
        if new_members != members:
            group.group_member = new_members
            group.save(update_fields=["group_member"])
            normalized += 1
    logger.info("[migrate_group_member] normalized groups: %s", normalized)

    # ---------- 第二步：存量系统组对账（按场景的已绑定通知组 + description 文案识别） ----------
    # 场景管理员组：命中 description 含「系统自动创建」的非删除组，标记 is_system
    # 并把成员改为角色「场景管理员」（避免抄死管理员）；多条或 0 条进人工修复清单。
    try:
        ResourceBindingScene = apps.get_model("scene", "ResourceBindingScene")
    except LookupError:
        ResourceBindingScene = None

    if ResourceBindingScene is None:
        logger.warning("[migrate_group_member] ResourceBindingScene unavailable, skip scene system group reconcile")
    else:
        # 场景 -> 已绑定通知组 ID 列表
        scene_groups = {}
        for binding in ResourceBindingScene.objects.filter(binding__resource_type=NOTICE_GROUP_RESOURCE_TYPE).values(
            "scene_id", "binding__resource_id"
        ):
            scene_id = binding["scene_id"]
            resource_id = binding["binding__resource_id"]
            if resource_id is None:
                continue
            scene_groups.setdefault(scene_id, set()).add(str(resource_id))

        manual_repair = []
        for scene_id, group_ids in scene_groups.items():
            candidates = list(
                NoticeGroup.objects.filter(
                    group_id__in=[int(gid) for gid in group_ids if str(gid).isdigit()],
                    is_deleted=False,
                    description__contains=SYSTEM_GROUP_DESCRIPTION_MARK,
                )
            )
            if len(candidates) == 1:
                group = candidates[0]
                group.is_system = True
                group.group_member = [{"type": "role", "value": ROLE_SCENE_ADMIN}]
                group.save(update_fields=["is_system", "group_member"])
            elif len(candidates) > 1:
                manual_repair.append(
                    {
                        "scene_id": scene_id,
                        "group_ids": [c.group_id for c in candidates],
                        "reason": "multiple_system_groups",
                    }
                )
            else:
                manual_repair.append({"scene_id": scene_id, "group_ids": [], "reason": "no_system_group"})

        if manual_repair:
            logger.warning("[migrate_group_member] manual repair list: %s", manual_repair)

    # ---------- 第三步：内置管理员组（默认场景 system_default 绑定的 group_id=1）额外标记 ----------
    # 该组 description 不含「系统自动创建」，不在第二步对账范围内，需单独补标 is_system。
    admin_group = NoticeGroup.objects.filter(group_id=ADMIN_NOTICE_GROUP_ID).first()
    if admin_group is not None and not admin_group.is_system:
        admin_group.is_system = True
        admin_group.save(update_fields=["is_system"])


def backwards(apps, schema_editor):
    """回滚：role 还原为成员变量，user 还原为字符串，并清除系统组标记。"""
    NoticeGroup = apps.get_model("notice", "NoticeGroup")
    role_to_variable = {
        ROLE_OPERATOR: OPERATOR_VARIABLE,
        ROLE_OPERATOR_LEADER: OPERATOR_LEADER_VARIABLE,
    }
    for group in NoticeGroup.objects.all():
        members = group.group_member or []
        old_members = []
        for member in members:
            if isinstance(member, dict):
                member_type = member.get("type")
                value = member.get("value", "")
                if member_type == "role" and value in role_to_variable:
                    old_members.append(role_to_variable[value])
                elif member_type == "role":
                    # 其他角色（如场景管理员）无法无损还原，保留原值字符串
                    old_members.append(value)
                else:
                    old_members.append(value)
            else:
                old_members.append(member)
        update_fields = []
        if old_members != members:
            group.group_member = old_members
            update_fields.append("group_member")
        if group.is_system:
            group.is_system = False
            update_fields.append("is_system")
        if update_fields:
            group.save(update_fields=update_fields)


class Migration(migrations.Migration):

    dependencies = [
        ("notice", "0009_remove_scene_id"),
    ]

    operations = [
        # ---------- NoticeGroup 扩展 ----------
        migrations.AddField(
            model_name="noticegroup",
            name="wecom_groups",
            field=models.JSONField(blank=True, default=list, verbose_name="群聊绑定"),
        ),
        migrations.AddField(
            model_name="noticegroup",
            name="is_system",
            field=models.BooleanField(default=False, verbose_name="是否系统组"),
        ),
        # ---------- 消息收敛规则 ----------
        migrations.CreateModel(
            name="NoticeConvergenceRule",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "created_at",
                    models.DateTimeField(default=django.utils.timezone.now, db_index=True, verbose_name="创建时间"),
                ),
                (
                    "created_by",
                    models.CharField(
                        blank=True, default="", db_index=True, max_length=32, null=True, verbose_name="创建者"
                    ),
                ),
                ("updated_at", models.DateTimeField(blank=True, db_index=True, null=True, verbose_name="更新时间")),
                (
                    "updated_by",
                    models.CharField(
                        blank=True, default="", db_index=True, max_length=32, null=True, verbose_name="修改者"
                    ),
                ),
                ("name", models.CharField(max_length=64, verbose_name="规则名称")),
                ("event_types", models.JSONField(default=list, verbose_name="适用通知类型")),
                ("window_minutes", models.PositiveIntegerField(default=5, verbose_name="收敛窗口（分钟）")),
                ("enabled", models.BooleanField(default=True, verbose_name="是否启用")),
            ],
            options={
                "verbose_name": "消息收敛规则",
                "verbose_name_plural": "消息收敛规则",
                "ordering": ["-id"],
            },
        ),
        # ---------- 持久化收敛窗口（临时表，不继承 OperateRecordModel） ----------
        migrations.CreateModel(
            name="NoticeConvergenceBucket",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("event_type", models.CharField(choices=EVENT_TYPE_CHOICES, max_length=32, verbose_name="事件类型")),
                ("final_recipient", models.CharField(max_length=128, verbose_name="最终接收对象")),
                ("channel", models.CharField(choices=NOTICE_CHANNEL_CHOICES, max_length=16, verbose_name="渠道")),
                ("scene_id", models.IntegerField(default=0, verbose_name="场景ID")),
                ("rule_snapshot", models.JSONField(default=dict, verbose_name="收敛规则快照")),
                ("notice_log_ids", models.JSONField(default=list, verbose_name="关联通知行ID列表")),
                ("window_start", models.DateTimeField(verbose_name="窗口开始时间")),
                ("window_end", models.DateTimeField(db_index=True, verbose_name="窗口结束时间")),
                (
                    "status",
                    models.CharField(
                        choices=CONVERGE_BUCKET_STATUS_CHOICES,
                        default="active",
                        max_length=16,
                        verbose_name="状态",
                    ),
                ),
                ("active_key", models.CharField(max_length=255, null=True, unique=True, verbose_name="活跃窗口唯一键")),
                ("count", models.IntegerField(default=0, verbose_name="窗口内消息条数")),
                ("updated_at", models.DateTimeField(auto_now=True, db_index=True, verbose_name="更新时间")),
            ],
            options={
                "verbose_name": "收敛窗口",
                "verbose_name_plural": "收敛窗口",
                "ordering": ["-id"],
            },
        ),
        # ---------- 平台通知模板 ----------
        migrations.CreateModel(
            name="NoticePlatformTemplate",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "created_at",
                    models.DateTimeField(default=django.utils.timezone.now, db_index=True, verbose_name="创建时间"),
                ),
                (
                    "created_by",
                    models.CharField(
                        blank=True, default="", db_index=True, max_length=32, null=True, verbose_name="创建者"
                    ),
                ),
                ("updated_at", models.DateTimeField(blank=True, db_index=True, null=True, verbose_name="更新时间")),
                (
                    "updated_by",
                    models.CharField(
                        blank=True, default="", db_index=True, max_length=32, null=True, verbose_name="修改者"
                    ),
                ),
                (
                    "template_type",
                    models.CharField(choices=TEMPLATE_TYPE_CHOICES, max_length=32, verbose_name="模板类型"),
                ),
                ("channel", models.CharField(choices=TEMPLATE_CHANNEL_CHOICES, max_length=16, verbose_name="渠道")),
                ("title", models.TextField(blank=True, null=True, verbose_name="模板标题")),
                ("body", models.TextField(verbose_name="模板正文")),
            ],
            options={
                "verbose_name": "平台通知模板",
                "verbose_name_plural": "平台通知模板",
                "ordering": ["-id"],
                "unique_together": {("template_type", "channel")},
            },
        ),
        # ---------- NoticeLogV2 扩展（新链路批次行） ----------
        # event_type 可空：旧链路行为空，旧扫描器依赖 event_type__isnull=True 只处理旧行
        migrations.AddField(
            model_name="noticelogv2",
            name="event_type",
            field=models.CharField(
                blank=True,
                choices=EVENT_TYPE_CHOICES,
                db_index=True,
                max_length=32,
                null=True,
                verbose_name="事件类型",
            ),
        ),
        migrations.AddField(
            model_name="noticelogv2",
            name="original_receivers",
            field=models.JSONField(blank=True, default=list, verbose_name="原始接收对象"),
        ),
        migrations.AddField(
            model_name="noticelogv2",
            name="converge_status",
            field=models.CharField(
                choices=CONVERGE_STATUS_CHOICES, default="normal", max_length=16, verbose_name="收敛状态"
            ),
        ),
        migrations.AddField(
            model_name="noticelogv2",
            name="is_test",
            field=models.BooleanField(default=False, verbose_name="是否测试发送"),
        ),
        # 幂等键哈希：MySQL 唯一索引允许多个 NULL，旧行/非幂等行为 NULL
        migrations.AddField(
            model_name="noticelogv2",
            name="dedup_key",
            field=models.CharField(blank=True, max_length=64, null=True, unique=True, verbose_name="幂等键"),
        ),
        migrations.AddConstraint(
            model_name="noticelogv2",
            constraint=models.CheckConstraint(
                check=models.Q(event_type__isnull=True) | ~models.Q(event_type=""),
                name="notice_logv2_event_type_not_empty",
            ),
        ),
        # ---------- 数据迁移：group_member 结构升级 + 系统组对账 ----------
        migrations.RunPython(forwards, backwards),
    ]
