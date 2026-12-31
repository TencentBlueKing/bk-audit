# -*- coding: utf-8 -*-
"""
策略规则与分派规则新增 deadline_config（时限配置）与 notice_template_config（策略自定义模板）。

- deadline_config：{enabled, duration, reminder, escalation}，空 = 时限不启用
- notice_template_config：{mode: default|custom, templates: {rtx/mail/sms/voice}}，空 = 跟随平台默认
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("strategy_v2", "0029_strategy_bksec_config"),
    ]

    operations = [
        migrations.AddField(
            model_name="strategyrule",
            name="deadline_config",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text="时限配置，空 = 时限不启用",
                verbose_name="时限配置",
            ),
        ),
        migrations.AddField(
            model_name="strategyrule",
            name="notice_template_config",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text="策略自定义模板，空 = 跟随平台默认",
                verbose_name="通知模板配置",
            ),
        ),
        migrations.AddField(
            model_name="dispatchrule",
            name="deadline_config",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text="时限配置，空 = 时限不启用",
                verbose_name="时限配置",
            ),
        ),
        migrations.AddField(
            model_name="dispatchrule",
            name="notice_template_config",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text="策略自定义模板，空 = 跟随平台默认",
                verbose_name="通知模板配置",
            ),
        ),
    ]
