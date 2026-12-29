# -*- coding: utf-8 -*-
"""
通知发送抢占字段：NoticeLogV2 增加 claim_at，用于发送任务与补偿任务之间的原子抢占，
避免正常任务与补偿任务重复发送。仅加可空字段，不回填历史数据。
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("notice", "0010_notice_wecom_and_convergence"),
    ]

    operations = [
        migrations.AddField(
            model_name="noticelogv2",
            name="claim_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True, verbose_name="发送抢占时间"),
        ),
    ]
