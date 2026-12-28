"""查询清单应与生产代码中的调用点一一对应，包括传给重试器和 Runner 的函数。"""
import ast
import json
import re
from collections import Counter
from io import StringIO
from pathlib import Path
from unittest import TestCase

from django.core.management import call_command

from services.web.bkbase.query_registry import QUERY_CHAINS


def query_scenes(source):
    lines = source.splitlines()
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    query_modules = {"bkbase_query", "services.web.bkbase.query"}
    query_functions = set()
    api_modules = {"api"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for name in node.names:
                local = name.asname or name.name
                if node.module == "services.web.bkbase" and name.name == "query":
                    query_modules.add(local)
                elif node.module == "services.web.bkbase.query" and name.name.startswith("query_sync"):
                    query_functions.add(local)
                elif node.module == "bk_resource" and name.name == "api":
                    api_modules.add(local)
        elif isinstance(node, ast.Import):
            query_modules.update(n.asname for n in node.names if n.name == "services.web.bkbase.query" and n.asname)

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in query_functions:
            is_es = False
        elif (
            isinstance(node, ast.Attribute)
            and node.attr.startswith("query_sync")
            and ast.unparse(node.value) in query_modules
        ):
            is_es = False
        elif (
            isinstance(node, ast.Attribute)
            and node.attr.startswith("es_query_")
            and ast.unparse(node.value) in {f"{name}.bk_log" for name in api_modules}
        ):
            is_es = True
        else:
            continue
        if is_es:
            # ES 的 scene 只在行尾声明，避免改变 BKLog 请求参数。
            match = re.search(r"#\s*scene=(\w+)\s*$", lines[node.lineno - 1])
            yield node.lineno, match[1] if match else None, True
        else:
            parent = parents[node]
            keywords = parent.keywords if isinstance(parent, ast.Call) else []
            scene = next((kw.value for kw in keywords if kw.arg == "scene"), None)
            yield node.lineno, scene.value if isinstance(scene, ast.Constant) else None, False


class QueryRegistryTests(TestCase):
    def test_missing_or_dynamic_scene_is_rejected(self):
        source = """
bkbase_query.query_sync(sql)
bkbase_query.query_sync_bulk(requests, scene=name)
FuncRunner(func=api.bk_log.es_query_scroll)
retry(bkbase_query.query_sync, sql=sql, scene="retry")
api.bk_log.es_query_search(**data)  # scene=search
"""
        self.assertEqual(
            sorted(query_scenes(source)),
            [(2, None, False), (3, None, False), (4, None, True), (5, "retry", False), (6, "search", True)],
        )

    def test_import_aliases_cannot_bypass_registry(self):
        source = """
from services.web.bkbase import query as q
from services.web.bkbase.query import query_sync as run
from bk_resource import api as sdk
q.query_sync_bulk(requests)
run(sql)
sdk.bk_log.es_query_search(**data)
"""
        self.assertEqual(sorted(query_scenes(source)), [(5, None, False), (6, None, False), (7, None, True)])

    def test_registry_covers_every_query_once(self):
        root = Path(__file__).resolve().parents[2]
        calls = []
        specs = {spec.chain_id: spec for spec in QUERY_CHAINS}
        self.assertEqual(len(specs), len(QUERY_CHAINS))
        for folder in ("apps", "services"):
            for path in (root / folder).rglob("*.py"):
                source = path.read_text(encoding="utf-8")
                if "query_sync" not in source and "es_query_" not in source:
                    continue
                for lineno, scene, is_es in query_scenes(source):
                    location = f"{path.relative_to(root)}:{lineno}"
                    self.assertIn(scene, specs, location)
                    self.assertEqual(specs[scene].engine == "es", is_es, location)
                    self.assertIn(specs[scene].module, path.relative_to(root / folder).parts[:-1], location)
                    calls.append(scene)
        self.assertEqual(Counter(calls), Counter(specs.keys()))

    def test_export(self):
        output = StringIO()
        call_command("export_query_chains", format="json", stdout=output)
        rows = {row["chain_id"]: row for row in json.loads(output.getvalue())}
        self.assertEqual(set(rows), {spec.chain_id for spec in QUERY_CHAINS})
        self.assertEqual(rows["strategy_rt_preview"]["routing_mode"], "bkbase_default")
        for scene in ("sql_data_search", "smart_page_sql"):
            self.assertEqual(rows[scene]["routing_mode"], "user_sql")
        output = StringIO()
        call_command("export_query_chains", format="markdown", stdout=output)
        lines = output.getvalue().splitlines()
        self.assertIn("permission_boundary", lines[0])
        self.assertEqual(len(lines), len(rows) + 2)
        self.assertTrue(all(line.count("|") == lines[0].count("|") for line in lines))
