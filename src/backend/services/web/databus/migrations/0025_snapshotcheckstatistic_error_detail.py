"""SnapshotCheckStatistic 增加失败原因与失败存储，供资产对账的检查结果指标上报使用。"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("databus", "0024_bkbase_v4_resources"),
    ]

    operations = [
        migrations.AddField(
            model_name="snapshotcheckstatistic",
            name="error_reason",
            field=models.CharField(
                blank=True,
                default=None,
                max_length=32,
                null=True,
                verbose_name="失败原因：timeout=超时，connection_error=连接失败，query_failed=查询返回失败，unknown=其他；成功为空",
            ),
        ),
        migrations.AddField(
            model_name="snapshotcheckstatistic",
            name="failed_storage",
            field=models.CharField(
                blank=True,
                default=None,
                max_length=32,
                null=True,
                verbose_name="查询失败的存储类型：doris/hdfs/all（两种都失败）；非存储查询失败为空",
            ),
        ),
    ]
