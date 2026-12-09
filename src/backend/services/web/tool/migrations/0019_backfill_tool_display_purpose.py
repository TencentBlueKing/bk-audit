# -*- coding: utf-8 -*-

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("tool", "0018_add_tool_display_purpose")]

    operations = [
        # 联调库已登记此迁移。保留节点并只声明 ORM 默认值，已有记录和数据库列不在此处改写。
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="tool",
                    name="display_purpose",
                    field=models.CharField(
                        choices=[("query", "数据查询"), ("analysis", "数据分析")],
                        default="query",
                        max_length=8,
                        null=True,
                        verbose_name="展示用途",
                    ),
                ),
            ],
        ),
    ]
