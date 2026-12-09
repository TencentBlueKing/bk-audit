"""SnapshotCheckStatistic 增加校验写入时间，上报时只采用最近一轮校验写入的统计。"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("databus", "0025_snapshotcheckstatistic_error_detail"),
    ]

    operations = [
        migrations.AddField(
            model_name="snapshotcheckstatistic",
            name="checked_at",
            field=models.DateTimeField(
                blank=True,
                default=None,
                null=True,
                verbose_name="最近一轮校验写入这条统计的时间；为空表示旧版本写入，上报时不再采用",
            ),
        ),
    ]
