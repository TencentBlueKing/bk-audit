"""在历史 Tool 模型上验证扩列、用途回填与回退。"""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from services.web.tool.models import Tool
from tests.base import FastTransactionTestCase


class ToolDisplayPurposeMigrationTest(FastTransactionTestCase):
    before = ("tool", "0017_tool_execution_and_data_source")
    expanded = ("tool", "0018_add_tool_display_purpose")
    backfilled = ("tool", "0019_backfill_tool_display_purpose")

    def migrate(self, target):
        executor = MigrationExecutor(connection)
        return executor.migrate([target]).apps.get_model("tool", "Tool")

    def restore_schema(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_copies_each_version_and_supports_inserts_from_the_old_process(self):
        self.addCleanup(self.restore_schema)
        old_tool = self.migrate(self.before)
        fixtures = [
            ({"output_config": {"display_purpose": "analysis"}}, "analysis"),
            ({"output_config": {"display_purpose": "query"}}, "query"),
            ({}, "query"),
            ({"output_config": {"display_purpose": ""}}, "query"),
            ({"output_config": {"display_purpose": None}}, "query"),
            ({"output_config": {"display_purpose": "ANALYSIS"}}, "query"),
            ({"output_config": []}, "query"),
        ]
        fields = {
            "namespace": "display-migration",
            "name": "Historical tool",
            "uid": "purpose-history",
            "tool_type": "api",
        }
        for version, (config, _) in enumerate(fixtures, start=1):
            old_tool.objects.create(**fields, version=version, config=config, is_deleted=version == 1)
        vision_tool = old_tool.objects.create(
            namespace=fields["namespace"], name="Vision tool", tool_type="bk_vision", version=1, config=fixtures[0][0]
        )

        expanded_tool = self.migrate(self.expanded)
        overlap = old_tool.objects.create(**fields, version=8, config=fixtures[0][0])
        assert expanded_tool.objects.get(pk=overlap.pk).display_purpose is None
        assert set(expanded_tool.objects.filter(uid=fields["uid"]).values_list("display_purpose", flat=True)) == {None}

        backfilled_tool = self.migrate(self.backfilled)
        expected = [*fixtures, fixtures[0]]
        assert (
            list(
                backfilled_tool.objects.filter(uid=fields["uid"])
                .order_by("version")
                .values_list("config", "display_purpose")
            )
            == expected
        )
        assert backfilled_tool.objects.get(pk=vision_tool.pk).display_purpose == "query"
        assert (
            Tool.objects.create(
                namespace="display-migration", name="New tool", tool_type="api", version=1
            ).display_purpose
            == "query"
        )

        late_new = old_tool.objects.create(
            namespace=fields["namespace"], name="Old process create", tool_type="api", version=1, config=fixtures[0][0]
        )
        late_version = old_tool.objects.create(**fields, version=9, config=fixtures[0][0])
        for pk in (late_new.pk, late_version.pk):
            current = Tool.objects.get(pk=pk)
            assert current.display_purpose is None
            assert current.effective_display_purpose == "analysis"
        assert Tool.last_version_tool(fields["uid"]).pk == late_version.pk

        Tool.objects.filter(pk=late_new.pk).update(display_purpose="query")
        assert Tool.objects.get(pk=late_new.pk).effective_display_purpose == "query"

        for tool_type, config in (("bk_vision", fixtures[0][0]), ("api", fixtures[5][0]), ("api", fixtures[6][0])):
            row = old_tool.objects.create(
                namespace=fields["namespace"], name="Old process default", tool_type=tool_type, version=1, config=config
            )
            assert Tool.objects.get(pk=row.pk).effective_display_purpose == "query"

        # 数据迁移回退保留已写入的新用途。复跑只处理旧写入者留下的 NULL。
        backfilled_tool.objects.filter(pk=overlap.pk).update(display_purpose="query")
        self.migrate(self.expanded)
        rerun_tool = self.migrate(self.backfilled)
        assert rerun_tool.objects.get(pk=late_version.pk).display_purpose == "analysis"
        assert rerun_tool.objects.get(pk=late_new.pk).display_purpose == "query"
        assert rerun_tool.objects.get(pk=overlap.pk).display_purpose == "query"

        # 扩列回退移除字段。旧应用仍从迁移前配置读取原用途。
        rolled_back_tool = self.migrate(self.before)
        assert rolled_back_tool.objects.get(pk=overlap.pk).config == fixtures[0][0]
