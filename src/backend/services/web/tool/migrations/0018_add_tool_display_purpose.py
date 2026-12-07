# -*- coding: utf-8 -*-

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("tool", "0017_tool_execution_and_data_source")]

    operations = [
        # 旧 Web ORM 省略该列时仍能写入，既有行先保留 NULL 供下一步回填。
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
