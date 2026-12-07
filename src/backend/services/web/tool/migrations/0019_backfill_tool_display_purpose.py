# -*- coding: utf-8 -*-

from django.db import migrations, models

BATCH_SIZE = 500


def backfill_tool_display_purpose(apps, schema_editor):
    """按版本保留原显式用途，同时保留配置原文供旧版本回退。"""
    tool = apps.get_model("tool", "Tool")
    pending = tool._base_manager.using(schema_editor.connection.alias).filter(display_purpose__isnull=True)
    last_pk = 0
    while rows := list(
        pending.filter(pk__gt=last_pk).order_by("pk").values_list("pk", "tool_type", "config")[:BATCH_SIZE]
    ):
        purposes = {"query": [], "analysis": []}
        for pk, tool_type, config in rows:
            output = config.get("output_config") if tool_type == "api" and isinstance(config, dict) else None
            purpose = (
                "analysis" if isinstance(output, dict) and output.get("display_purpose") == "analysis" else "query"
            )
            purposes[purpose].append(pk)
        for purpose, ids in purposes.items():
            pending.filter(pk__in=ids).update(display_purpose=purpose)
        last_pk = rows[-1][0]


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("tool", "0018_add_tool_display_purpose")]

    operations = [
        # ORM 默认仅登记在 Django 状态中，数据库继续允许旧 Web 写入 NULL。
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
        migrations.RunPython(backfill_tool_display_purpose, migrations.RunPython.noop),
    ]
