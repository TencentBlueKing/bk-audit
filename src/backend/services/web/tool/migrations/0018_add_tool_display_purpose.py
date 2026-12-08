# -*- coding: utf-8 -*-

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("tool", "0017_tool_execution_and_data_source")]

    operations = [
        # 旧 Web ORM 可继续省略该列，已有行读取时使用默认用途。
        migrations.AddField(
            model_name="tool",
            name="display_purpose",
            field=models.CharField(
                choices=[("query", "数据查询"), ("analysis", "数据分析")],
                max_length=8,
                null=True,
                verbose_name="展示用途",
            ),
        ),
    ]
