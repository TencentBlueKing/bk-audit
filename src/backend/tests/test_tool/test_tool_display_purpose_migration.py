"""验证展示用途扩列以及存量工具的缺省读值。"""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from services.web.tool.models import Tool
from tests.base import FastTransactionTestCase


class ToolDisplayPurposeMigrationTest(FastTransactionTestCase):
    def restore_schema(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_existing_values_are_not_backfilled(self):
        self.addCleanup(self.restore_schema)
        executor = MigrationExecutor(connection)
        old_apps = executor.migrate([("tool", "0017_tool_execution_and_data_source")]).apps
        old_tool = old_apps.get_model("tool", "Tool")
        fields = {"namespace": "display-migration", "name": "Historical tool", "tool_type": "api"}
        config = {"output_config": {"display_purpose": "analysis"}}
        existing = old_tool.objects.create(**fields, version=1, config=config)

        self.restore_schema()
        late = old_tool.objects.create(**fields, version=1, config=config)
        for pk in (existing.pk, late.pk):
            current = Tool.objects.get(pk=pk)
            assert current.config == config
            assert current.display_purpose is None
            assert current.effective_display_purpose == "query"

        assert Tool.objects.create(**fields, version=1).display_purpose == "query"
        assert (
            Tool.objects.create(**fields, version=1, display_purpose="analysis").effective_display_purpose == "analysis"
        )
