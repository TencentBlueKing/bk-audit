# -*- coding: utf-8 -*-
"""
- RiskDeadlineInstance：保存风险创建时固化的时限快照与实际计时/催单/升级调度状态
- Risk.notice_target_snapshot：风险创建时按角色固化用户组引用快照；
"""

import django.utils.timezone
from django.db import migrations, models
from django.utils.translation import gettext_lazy as _

DEADLINE_STATUS_CHOICES = [("pending", "待确认/未开始计时"), ("active", "计时中"), ("stopped", "已停止")]


class Migration(migrations.Migration):

    dependencies = [
        ("risk", "0077_ticketnode_last_synced_at.py"),
    ]

    operations = [
        migrations.CreateModel(
            name="RiskDeadlineInstance",
            fields=[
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
                ("id", models.BigAutoField(primary_key=True, serialize=False, verbose_name="ID")),
                ("risk_id", models.CharField(db_index=True, max_length=255, verbose_name="风险ID")),
                ("strategy_id", models.BigIntegerField(verbose_name="策略ID")),
                ("matched_rule_id", models.BigIntegerField(blank=True, null=True, verbose_name="命中规则ID")),
                ("config_snapshot", models.JSONField(default=dict, verbose_name="原始时限配置快照")),
                ("resolved_duration", models.JSONField(default=dict, verbose_name="解析后的有效时限")),
                ("deadline_started_at", models.DateTimeField(blank=True, null=True, verbose_name="计时开始时间")),
                ("due_at", models.DateTimeField(blank=True, db_index=True, null=True, verbose_name="到期时间")),
                ("reminder_interval", models.JSONField(default=dict, verbose_name="解析后的催单间隔")),
                ("reminder_max_count", models.IntegerField(blank=True, null=True, verbose_name="催单次数上限")),
                ("reminder_sent_count", models.IntegerField(default=0, verbose_name="已催单次数")),
                (
                    "next_reminder_at",
                    models.DateTimeField(blank=True, db_index=True, null=True, verbose_name="下次催单时间"),
                ),
                (
                    "escalation_user_group_id",
                    models.BigIntegerField(blank=True, null=True, verbose_name="升级用户组ID"),
                ),
                (
                    "escalation_at",
                    models.DateTimeField(blank=True, db_index=True, null=True, verbose_name="升级触发时间"),
                ),
                ("escalation_sent_at", models.DateTimeField(blank=True, null=True, verbose_name="升级通知发送时间")),
                ("cycle_no", models.IntegerField(default=1, verbose_name="计时周期号")),
                (
                    "status",
                    models.CharField(
                        choices=DEADLINE_STATUS_CHOICES, default="pending", max_length=16, verbose_name="状态"
                    ),
                ),
            ],
            options={
                "verbose_name": "风险时限实例",
                "verbose_name_plural": "风险时限实例",
                "db_table": "risk_deadline_instance",
                "ordering": ["-id"],
                "unique_together": {("risk_id", "cycle_no")},
            },
        ),
        migrations.AddField(
            model_name="risk",
            name="notice_target_snapshot",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text=_("按角色固化用户组引用快照"),
                verbose_name="通知目标快照",
            ),
        ),
    ]
