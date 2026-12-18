"""V4 Flow 与节点命名规则：2-50字符、小写字母开头、仅含小写字母/数字/中划线，构图引用一致，存量兼容，V3不变。"""

import re
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
from unittest import mock

import requests
from django.test import SimpleTestCase, override_settings

from services.web.analyze.constants import FlowDataSourceNodeType
from services.web.bkbase import common, flow
from services.web.bkbase.exceptions import BKBaseResourceMappingError

NODE_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,49}$")


class FlowNodeNameTests(SimpleTestCase):
    def setUp(self):
        self.enterContext(
            mock.patch.object(requests.Session, "request", side_effect=AssertionError("real HTTP forbidden"))
        )

    @override_settings(BKBASE_V4_STREAM_CLUSTER="synthetic_stream")
    def test_long_multi_input_names_match_controller_map_sql_inputs_and_storage_link(self):
        ids = ["1_" + "same_long_input_" * 5 + suffix for suffix in ("a", "b")]
        strategy = SimpleNamespace(
            strategy_id=7, strategy_name="synthetic", namespace="audit", sql="SELECT * FROM input", backend_data={}
        )
        storage = mock.Mock()
        storage.build_node_config.return_value = {
            "node_type": "doris",
            "cluster": "legacy",
            "expires": "7d",
            "physical_table_name": "audit_db.events",
        }
        seen = {}
        controller = SimpleNamespace(
            strategy=strategy,
            rt_ids=ids,
            check_source_type=lambda rt: FlowDataSourceNodeType.REALTIME,
            storage_nodes=[mock.Mock(return_value=storage)],
        )

        def sql_config(biz_id):
            seen.update(controller.rt_node_map)
            return {"node_type": "realtime"}

        controller._build_sql_node_config = sql_config
        refs = {
            rt: {"kind": "ResultTable", "tenant": "tenant_a", "namespace": "inputs", "name": "physical_" + str(i)}
            for i, rt in enumerate(ids)
        }
        cluster = {"kind": "Doris", "tenant": "tenant_a", "namespace": "clusters", "name": "doris"}
        with mock.patch.object(flow, "_input_result_table_refs", return_value=refs), mock.patch.object(
            flow.metadata_service,
            "get_result_tables",
            return_value=[{"result_table_id": rt, "bk_biz_id": 1} for rt in ids],
        ), mock.patch.object(
            flow.GlobalMetaConfig, "get", return_value={"operation_config": {"start_position": "continue"}}
        ), mock.patch.object(
            flow.storage_service, "resolve_storage_cluster", return_value=cluster
        ), mock.patch.object(
            flow, "_save_operation_binding"
        ):
            result = flow.build_controller_spec(controller, context={"tenant": "tenant_a", "namespace": "audit"})
        sources, sql, saved_storage = result["nodes"][:2], result["nodes"][2], result["nodes"][3]
        self.assertTrue(all(len(node["name"]) <= 50 for node in result["nodes"]))
        self.assertTrue(all(NODE_NAME_RE.fullmatch(node["name"]) for node in result["nodes"]))
        self.assertTrue(all("--" not in node["name"] and not node["name"].endswith("-") for node in result["nodes"]))
        self.assertEqual(len({node["name"] for node in sources}), 2)
        self.assertEqual(controller.rt_node_map, seen)
        self.assertEqual(controller.rt_node_map, dict(zip(ids, [node["name"] for node in sources])))
        self.assertEqual(sql["inputs"], [seen[rt] for rt in ids])
        self.assertEqual(saved_storage["input"], sql["name"])
        self.assertEqual([node["data"] for node in sources], list(refs.values()))
        self.assertEqual(saved_storage["storage"], cluster)

    def test_generated_node_names_follow_lowercase_hyphen_rule_and_keep_digest(self):
        cases = [
            ("src", ("591_BkLog_Audit",), "src-591-bklog-audit-"),
            ("sql", (7,), "sql-7-"),
            ("store", (7, "doris"), "store-7-doris-"),
            ("src", ("1_MyTable.Event__V2",), "src-1-mytable-event-v2-"),
            ("src", ("___",), "src-"),
            ("src", ("",), "src-"),
        ]
        for prefix, parts, expected_prefix in cases:
            with self.subTest(prefix=prefix, parts=parts):
                name = flow.node_name(prefix, *parts)
                digest = common.stable_name(prefix, *parts)[-12:]
                self.assertLessEqual(len(name), 50)
                self.assertRegex(name, NODE_NAME_RE)
                self.assertNotIn("--", name)
                self.assertEqual(name, f"{expected_prefix}{digest}")

    def test_case_and_separator_differences_remain_distinct_via_digest(self):
        first = flow.node_name("src", "1_Foo_Bar")
        second = flow.node_name("src", "1_foo-bar")
        self.assertRegex(first, NODE_NAME_RE)
        self.assertRegex(second, NODE_NAME_RE)
        self.assertTrue(first.startswith("src-1-foo-bar-"))
        self.assertTrue(second.startswith("src-1-foo-bar-"))
        self.assertNotEqual(first, second)

    def test_invalid_or_overlong_prefix_is_rejected(self):
        for prefix in ("1src", "___", "", "a" * 38):
            with self.subTest(prefix=prefix), self.assertRaises(BKBaseResourceMappingError):
                flow.node_name(prefix, "x")

    def test_all_node_families_bound_long_names_without_losing_hash_suffix(self):
        for prefix in ("src", "sql", "store"):
            first, second = "same_readable_" * 8 + "a", "same_readable_" * 8 + "b"
            with self.subTest(prefix=prefix):
                a, b = flow.node_name(prefix, first), flow.node_name(prefix, second)
                self.assertLessEqual(len(a), 50)
                self.assertLessEqual(len(b), 50)
                self.assertRegex(a, NODE_NAME_RE)
                self.assertRegex(b, NODE_NAME_RE)
                self.assertNotIn("--", a)
                self.assertNotIn("--", b)
                self.assertEqual(a[-12:], common.stable_name(prefix, first)[-12:])
                self.assertEqual(b[-12:], common.stable_name(prefix, second)[-12:])
                self.assertNotEqual(a, b)
                self.assertEqual(a, flow.node_name(prefix, first))
        exact = flow.node_name("src", "x" * 100)
        self.assertEqual(len(exact), 50)
        self.assertRegex(exact, NODE_NAME_RE)

    def test_flow_name_follows_same_rule_and_other_resources_keep_stable_name(self):
        generated = flow.flow_name(7)
        self.assertRegex(generated, NODE_NAME_RE)
        self.assertEqual(generated, f"flow-7-{common.stable_name('flow', 7)[-12:]}")
        long_flow = flow.flow_name("x" * 100)
        self.assertEqual(len(long_flow), 50)
        self.assertRegex(long_flow, NODE_NAME_RE)
        value = "resource_name_" * 8
        original = common.stable_name("c", value)
        self.assertEqual(len(original), 50)
        self.assertEqual(flow.stable_name("c", value), original)

    @override_settings(BKBASE_V4_STREAM_CLUSTER="synthetic_stream")
    def test_apply_rule_flow_creates_new_flow_with_compliant_metadata_name(self):
        strategy = SimpleNamespace(strategy_id=7, namespace="audit", backend_data={})
        spec = {
            "operation_config": {"start_position": "continue"},
            "nodes": [
                {
                    "kind": "StreamSourceNode",
                    "name": flow.node_name("src", "1_input"),
                    "data": {"kind": "ResultTable", "tenant": "tenant_a", "namespace": "inputs", "name": "input"},
                },
                {
                    "kind": "StreamNode",
                    "name": flow.node_name("sql", 7),
                    "inputs": [flow.node_name("src", "1_input")],
                    "output": "1_output",
                    "config": {"sql": "SELECT 1"},
                },
            ],
        }
        expected_name = flow.flow_name(7)
        created = {}

        def save_binding(context, target, patch, *, remove=(), before_flow_edit=False):
            binding = target.backend_data.setdefault("bkbase_v4", {})
            binding.update(deepcopy(patch))
            for key in remove:
                binding.pop(key, None)
            return binding

        def create_flow(**kwargs):
            created.update(kwargs)
            return {
                "kind": "Flow",
                "metadata": deepcopy(kwargs["metadata"]),
                "spec": deepcopy(kwargs["spec"]),
                "status": {"phase": "Pending"},
            }

        with mock.patch.object(flow.flow_operation, "assert_detached"), mock.patch.object(
            flow, "_save_operation_binding", side_effect=save_binding
        ), mock.patch.object(flow, "_validate_flow_inputs"), mock.patch.object(
            flow.GlobalMetaConfig, "get", return_value={}
        ), mock.patch.object(
            flow, "resource_lock", return_value=nullcontext()
        ), mock.patch.object(
            flow, "get_resource_or_none", return_value=None
        ), mock.patch.object(
            flow, "_write_flow_request", side_effect=lambda ctx, st, fn, **kw: create_flow(**kw)
        ):
            flow.apply_rule_flow({"tenant": "tenant_a", "namespace": "audit"}, strategy, spec)

        self.assertEqual(created["metadata"]["name"], expected_name)
        self.assertRegex(created["metadata"]["name"], NODE_NAME_RE)
        self.assertEqual(strategy.backend_data["bkbase_v4"]["flow"]["name"], expected_name)

    def test_existing_fifty_character_formal_node_names_are_preserved_by_alignment(self):
        source = {
            "kind": "StreamSourceNode",
            "name": "s" * 50,
            "data": {"kind": "ResultTable", "tenant": "tenant_a", "namespace": "inputs", "name": "input"},
        }
        sql = {
            "kind": "StreamNode",
            "name": "q" * 50,
            "inputs": [source["name"]],
            "output": "1_output",
            "config": {"sql": "old"},
        }
        old = {"nodes": [source, sql]}
        desired = deepcopy(old)
        desired["nodes"][0]["name"] = "new_generated_source"
        desired["nodes"][1].update(name="new_generated_sql", inputs=["new_generated_source"], config={"sql": "new"})
        result = flow._merged_spec(old, desired, preserve_storage_targets=True)
        self.assertEqual([node["name"] for node in result["nodes"]], [source["name"], sql["name"]])
        self.assertEqual(result["nodes"][1]["inputs"], [source["name"]])

    def test_explicit_overlong_node_name_is_rejected_before_platform_write(self):
        with self.assertRaises(BKBaseResourceMappingError):
            flow.validate_graph([{"kind": "StreamSourceNode", "name": "x" * 51}])

    def test_existing_overlong_formal_node_names_and_es_write_alias_extra_fields_are_preserved(self):
        old_src = {
            "kind": "StreamSourceNode",
            "name": "legacy_existing_source_" + "a" * 35,
            "data": {"kind": "ResultTable", "tenant": "tenant_a", "namespace": "inputs", "name": "input"},
        }
        old_sql = {
            "kind": "StreamNode",
            "name": "legacy_existing_sql_" + "b" * 35,
            "inputs": [old_src["name"]],
            "output": "1_output",
            "config": {"sql": "old"},
        }
        old_es = {
            "kind": "EsStorageNode",
            "name": "legacy_es_node",
            "input": old_sql["name"],
            "storage": {"kind": "ElasticSearch", "tenant": "tenant_a", "namespace": "clusters", "name": "es"},
            "write_alias": {"TimeBased": {"format": "write_%Y%m%d_rt", "timezone": "UTC", "platform_extra": True}},
        }
        old = {"nodes": [old_src, old_sql, old_es]}
        desired = deepcopy(old)
        desired["nodes"][0]["name"] = "src-new-123456789012"
        desired["nodes"][1].update(name="sql-new-123456789012", inputs=["src-new-123456789012"], config={"sql": "new"})
        desired["nodes"][2].update(
            name="store-new-123456789012",
            input="sql-new-123456789012",
            write_alias={"TimeBased": {"format": "write_{yyyyMMdd}_rt"}},
        )
        result = flow._merged_spec(old, desired, preserve_storage_targets=True)
        self.assertEqual([n["name"] for n in result["nodes"]], [old_src["name"], old_sql["name"], old_es["name"]])
        self.assertEqual(result["nodes"][2]["write_alias"], old_es["write_alias"])
        # 若物理目标 format 真实改变仍拒绝
        desired["nodes"][2]["write_alias"] = {"TimeBased": {"format": "write_%Y%m%d_other_rt"}}
        with self.assertRaises(BKBaseResourceMappingError):
            flow._merged_spec(old, desired, preserve_storage_targets=True)

    @override_settings(BKBASE_API_VERSION="v3")
    def test_v3_controller_keeps_legacy_entry_without_using_v4_node_naming(self):
        legacy = mock.Mock(return_value="legacy result")
        controller = SimpleNamespace(_update_or_create_bkbase_flow_v3=legacy)
        with mock.patch.object(flow, "node_name", create=True, side_effect=AssertionError("V4 naming must not run")):
            self.assertEqual(flow.configure_rule_controller(controller), "legacy result")
        legacy.assert_called_once_with()
