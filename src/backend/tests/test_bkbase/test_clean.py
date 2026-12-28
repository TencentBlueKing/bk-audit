"""共享Clean删除顺序、规则转换与发布版本验证。"""
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest import mock

from bk_resource.exceptions import APIRequestError
from django.test import SimpleTestCase, override_settings

from apps.meta.utils.fields import FIELD_TYPE_LONG, FIELD_TYPE_OBJECT, FIELD_TYPE_STRING
from services.web.bkbase import clean
from services.web.bkbase.constants import BKBASE_V4_MAX_POLLS, TaskState
from services.web.bkbase.exceptions import (
    BKBaseResourceMappingError,
    BKBaseSharedResourceProtected,
)
from services.web.databus.collector.etl.etl_config_handler.base import BkBaseConfig
from services.web.databus.collector.etl.etl_config_handler.bk_base_json import (
    BkBaseJsonConfig,
)
from services.web.databus.collector.etl.etl_config_handler.bk_log_delimiter import (
    DelimiterConfig,
)
from services.web.databus.collector.etl.etl_config_handler.bk_log_json import JsonConfig
from services.web.databus.collector.etl.etl_config_handler.bk_log_regexp import (
    RegexpConfig,
)
from services.web.databus.collector_plugin.handlers import PluginEtlHandler
from services.web.databus.constants import (
    DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY,
    DEFAULT_STORAGE_CONFIG_KEY,
    CustomTypeEnum,
)
from services.web.databus.models import PluginSceneChoices


@override_settings(BKBASE_API_VERSION="v4")
class CleanTests(SimpleTestCase):
    def setUp(self):
        self.context = {"version": "v4", "tenant": "tenant_a", "namespace": "audit"}
        self.ref = {"kind": "Clean", "tenant": "tenant_a", "namespace": "audit", "name": "clean_a"}

    def test_real_collector_scalar_builder_assigns_the_entire_previous_value(self):
        producer = SimpleNamespace(
            system_id="system_a", collector_config_id="15", data_id=11, uniq_label_id=lambda: "label"
        )
        rules = clean.convert_rules({"extract": BkBaseConfig.build_custom_field_config(producer)})
        assigns = {rule["output_id"]: rule for rule in rules if rule["operator"]["type"] == "assign"}
        for target, source, output_type in (
            ("system_id", "__system_id", "string"),
            ("collector_config_id", "__collector_config_id", "int"),
            ("bk_data_id", "__bk_data_id", "int"),
        ):
            with self.subTest(target=target):
                self.assertEqual(assigns[target]["input_id"], source)
                self.assertEqual(
                    assigns[target]["operator"], {"type": "assign", "key_index": None, "output_type": output_type}
                )

    def test_direct_scalar_conversion_does_not_generalize_explicit_paths_or_other_subtypes(self):
        for subtype, path, expected in (
            ("assign_value", {}, None),
            ("assign_value", {"key": ""}, ""),
            ("assign_value", {"key": "field"}, "field"),
            ("assign_value", {"index": 0}, "0"),
            ("assign_obj", {}, ""),
            ("assign_json", {"key": "__all_keys__"}, None),
            ("assign_json", {"key": ""}, ""),
            ("assign_json", {"key": "payload"}, "payload"),
            ("assign_json", {"index": 0, "key": "__all_keys__"}, "0"),
            ("assign_obj", {"key": "__all_keys__"}, "__all_keys__"),
        ):
            with self.subTest(subtype=subtype, path=path):
                [rule] = clean.convert_rules(
                    {
                        "extract": {
                            "type": "assign",
                            "subtype": subtype,
                            "assign": {"assign_to": "result", "type": "string", **path},
                        }
                    }
                )
                self.assertEqual(rule["operator"]["key_index"], expected)

    @staticmethod
    def normal_dataid_config():
        """保留真实 BK_BASE_JSON 模板，仅提供不需要 ORM 的构造上下文。"""
        producer = SimpleNamespace(
            uniq_label_id=lambda: "label",
            build_custom_field_config=lambda: [],
            assign_other_fields=[],
            time_conf={},
        )
        return BkBaseJsonConfig.build_config(producer, {"next": {"next": []}})

    def test_normal_dataid_builder_assigns_the_entire_decoded_object_to_log(self):
        config = self.normal_dataid_config()
        [decode, log] = clean.convert_rules(config)
        self.assertEqual(decode, {"input_id": "__raw_data", "output_id": "json_data", "operator": {"type": "json_de"}})
        self.assertEqual(
            log,
            {
                "input_id": "json_data",
                "output_id": "log",
                "operator": {"type": "assign", "key_index": None, "output_type": "text"},
            },
        )

    def test_json_string_reads_source_path_and_assigns_standard_field(self):
        cases = (
            (BkBaseJsonConfig, "RawDetails", {"use_json_string": True}, None),
            (JsonConfig, "attributes/RawDetails", {}, CustomTypeEnum.OTLP_LOG.value),
        )
        for handler, path, params, custom_type in cases:
            with self.subTest(path=path):
                producer = handler.__new__(handler)
                producer.label_ids = set()
                producer.etl_params = params
                producer.join_data_rt = None
                producer.collector = SimpleNamespace(custom_type=custom_type)
                producer.fields = [
                    {
                        "field_name": "timestamp",
                        "field_type": FIELD_TYPE_STRING,
                        "is_time": True,
                        "option": {"path": "ts"},
                    },
                    {"field_name": "extend_data", "field_type": FIELD_TYPE_OBJECT, "option": {"path": path}},
                ]
                with mock.patch.object(BkBaseConfig, "assign_other_fields", []), mock.patch.object(
                    BkBaseConfig, "assign_build_in_fields", []
                ), mock.patch.object(BkBaseConfig, "build_custom_field_config", return_value=[]), mock.patch(
                    "services.web.databus.collector.etl.etl_config_handler.base.system_snapshot_table",
                    return_value=None,
                ):
                    rules = clean.convert_rules(producer.json_config)
                    with self.settings(BKBASE_API_VERSION="v3"):
                        legacy_rules = clean.convert_rules(producer.json_config)

                for generated in (rules, legacy_rules):
                    by_output = {rule["output_id"]: rule for rule in generated}
                    decoder = by_output[by_output["extend_data"]["input_id"]]
                    self.assertEqual(decoder["operator"]["type"], "json_de")
                    source = by_output[decoder["input_id"]]
                    for key in reversed(path.split("/")):
                        self.assertEqual(source["operator"]["type"], "get")
                        self.assertEqual(source["operator"]["key_index"], [{"type": "key", "value": key}])
                        source = by_output[source["input_id"]]
                self.assertEqual(producer.fields[1]["option"]["path"], path)

    def test_normal_dataid_uses_custom_strategy_and_keeps_required_time_validation(self):
        optional_fields = ("instance_data", "instance_origin_data", "extend_data")
        producer = BkBaseJsonConfig.__new__(BkBaseJsonConfig)
        producer.label_ids = set()
        producer.fields = [
            {"field_name": "timestamp", "field_type": FIELD_TYPE_STRING, "is_time": True, "option": {"path": "ts"}},
            *[
                {"field_name": name, "field_type": FIELD_TYPE_OBJECT, "option": {"path": name}}
                for name in (*optional_fields, "other_payload")
            ],
        ]
        producer.etl_params = {"use_json_string": True}
        producer.join_data_rt = None
        with mock.patch.object(BkBaseJsonConfig, "assign_other_fields", []), mock.patch.object(
            BkBaseJsonConfig, "build_custom_field_config", return_value=[]
        ), mock.patch(
            "services.web.databus.collector.etl.etl_config_handler.base.system_snapshot_table", return_value=None
        ):
            with self.settings(BKBASE_API_VERSION="v3"):
                legacy_config = producer.json_config
            v4_config = producer.json_config
            producer.etl_params["use_json_string"] = False
            object_config = producer.json_config

        legacy_rules = clean.convert_rules(legacy_config)
        expected = deepcopy(legacy_rules)
        nullable_decoders = {f"{field}_extract_json_tmp" for field in optional_fields}
        for rule in expected:
            if rule["output_id"] in nullable_decoders:
                rule["operator"]["error_strategy"] = "null"

        self.assertNotIn("error_strategy", legacy_config)
        data_ref = {**self.ref, "kind": "DataId", "name": "input_a"}
        spec = clean.build_clean_spec(
            {"json_config": json.dumps(v4_config), "raw_data_id": 11},
            data_ref=data_ref,
            logical_id="1_output",
            rt_owner=False,
        )
        self.assertEqual(spec["error_strategy"], "custom")
        self.assertEqual(spec["rules"], expected)
        [time_rule] = [rule["operator"] for rule in spec["rules"] if rule["output_id"] == "timestamp"]
        self.assertTrue(time_rule["is_time_field"])
        self.assertNotIn("fallback", time_rule)
        self.assertNotIn("time_fallback", time_rule)
        for rule in legacy_rules:
            self.assertNotIn("error_strategy", rule["operator"])
        self.assertEqual(object_config["error_strategy"], "custom")
        self.assertEqual(
            [rule["output_id"] for rule in clean.convert_rules(object_config) if rule["operator"]["type"] == "json_de"],
            ["json_data"],
        )

    def test_bklog_templates_share_custom_strategy_without_time_fallback(self):
        cases = (
            (JsonConfig, "ts", {}, "json_de"),
            (DelimiterConfig, "0", {"delimiter": "|"}, "split_str"),
            (RegexpConfig, "ts", {"regexp": "^(?<ts>[0-9]+)$", "regexp_keys": ["ts"]}, "regex"),
        )
        for handler, path, etl_params, parser in cases:
            with self.subTest(handler=handler.__name__):
                producer = handler.__new__(handler)
                producer.label_ids = set()
                producer.fields = [
                    {
                        "field_name": "timestamp",
                        "field_type": FIELD_TYPE_STRING,
                        "is_time": True,
                        "option": {"path": path},
                    }
                ]
                producer.etl_params = etl_params
                producer.join_data_rt = None
                with mock.patch.object(BkBaseConfig, "assign_other_fields", []), mock.patch.object(
                    BkBaseConfig, "assign_build_in_fields", []
                ), mock.patch.object(BkBaseConfig, "build_custom_field_config", return_value=[]), mock.patch(
                    "services.web.databus.collector.etl.etl_config_handler.base.system_snapshot_table",
                    return_value=None,
                ):
                    config = producer.json_config
                    with self.settings(BKBASE_API_VERSION="v3"):
                        legacy_config = producer.json_config

                self.assertEqual(config["error_strategy"], "custom")
                self.assertNotIn("error_strategy", legacy_config)
                rules = clean.convert_rules(config)
                self.assertEqual(rules, clean.convert_rules(legacy_config))
                self.assertIn(parser, {rule["operator"]["type"] for rule in rules})
                [time_rule] = [rule["operator"] for rule in rules if rule["output_id"] == "timestamp"]
                self.assertTrue(time_rule["is_time_field"])
                self.assertNotIn("fallback", time_rule)
                self.assertNotIn("time_fallback", time_rule)

    def test_api_push_retry_preserves_nested_field_paths(self):
        producer = JsonConfig.__new__(JsonConfig)
        producer.label_ids = set()
        producer.fields = [
            {
                "field_name": name,
                "field_type": field_type,
                "option": {"key": f"attributes/{name}", "path": f"attributes/{name}"},
            }
            for name, field_type in (("start_time", FIELD_TYPE_LONG), ("instance_data", FIELD_TYPE_OBJECT))
        ]
        original = deepcopy(producer.fields)
        for _ in range(2):
            scalar, objects, nested, nested_objects = producer.check_field_level()
            self.assertEqual((scalar, objects), ([], []))
            self.assertEqual(nested_objects["attributes"][0]["option"]["path"], "instance_data")
            [time_rule] = producer.add_next_assign_start_time(nested["attributes"])
            self.assertEqual(time_rule["assign"][0]["key"], "start_time")
            self.assertEqual(producer.fields, original)

    def test_log_collectors_and_api_push_only_null_optional_audit_json_decoders(self):
        optional_json = ("instance_data", "instance_origin_data", "extend_data")
        field_names = ("timestamp", *optional_json, "other")
        cases = (
            (JsonConfig, {"use_json_string": True}, field_names, None, optional_json),
            (
                JsonConfig,
                {},
                tuple(f"attributes/{name}" for name in field_names),
                CustomTypeEnum.OTLP_LOG.value,
                optional_json,
            ),
            (DelimiterConfig, {"delimiter": "|"}, ("0", "1", "2", "3", "4"), None, optional_json),
            (
                DelimiterConfig,
                {"delimiter": "|"},
                ("0", "1/instance", "1/origin", "2/extend", "2/other"),
                None,
                ("instance_data", "instance_origin_data"),
            ),
            (
                RegexpConfig,
                {"regexp": "^(?<ts>[0-9]+).*$", "regexp_keys": ["ts"]},
                ("ts", "instance", "origin", "extend", "other"),
                None,
                optional_json,
            ),
        )
        for handler, etl_params, paths, custom_type, expected_nullable in cases:
            with self.subTest(handler=handler.__name__, paths=paths):
                producer = handler.__new__(handler)
                producer.label_ids = set()
                producer.etl_params = etl_params
                producer.join_data_rt = None
                producer.collector = SimpleNamespace(custom_type=custom_type)
                fields = [
                    {
                        "field_name": name,
                        "field_type": FIELD_TYPE_STRING if name == "timestamp" else FIELD_TYPE_OBJECT,
                        "is_time": name == "timestamp",
                        "option": {"path": path},
                    }
                    for name, path in zip(field_names, paths)
                ]
                with mock.patch.object(BkBaseConfig, "assign_other_fields", []), mock.patch.object(
                    BkBaseConfig, "assign_build_in_fields", []
                ), mock.patch.object(BkBaseConfig, "build_custom_field_config", return_value=[]), mock.patch(
                    "services.web.databus.collector.etl.etl_config_handler.base.system_snapshot_table",
                    return_value=None,
                ):
                    original_fields = deepcopy(fields)
                    producer.fields = fields
                    config = producer.json_config
                    # API Push 下发失败时会复用原始参数，重试必须保留二级字段的父路径。
                    self.assertEqual(fields, original_fields)
                    self.assertEqual(clean.convert_rules(producer.json_config), clean.convert_rules(config))
                    with self.settings(BKBASE_API_VERSION="v3"):
                        legacy_config = producer.json_config

                spec = clean.build_clean_spec(
                    {"json_config": config, "raw_data_id": 11},
                    data_ref={**self.ref, "kind": "DataId", "name": "input_a"},
                    logical_id="1_output",
                    rt_owner=False,
                )
                self.assertEqual(spec["error_strategy"], "custom")
                rules = spec["rules"]
                tolerant_decoders = [rule for rule in rules if rule["operator"].get("error_strategy") == "null"]
                self.assertEqual({rule["operator"]["type"] for rule in tolerant_decoders}, {"json_de"})
                nullable_outputs = {rule["output_id"] for rule in tolerant_decoders}
                self.assertEqual(
                    {rule["output_id"] for rule in rules if rule["input_id"] in nullable_outputs},
                    set(expected_nullable),
                )
                for rule in rules:
                    rule["operator"].pop("error_strategy", None)
                self.assertEqual(rules, clean.convert_rules(legacy_config))

    def test_whole_object_log_reuses_formal_readback_but_does_not_hide_explicit_path_changes(self):
        data_ref = {**self.ref, "kind": "DataId", "name": "input_a"}
        rt_ref = {**self.ref, "kind": "ResultTable", "name": "output_a"}
        rules = clean.build_clean_spec(
            {"json_config": self.normal_dataid_config(), "raw_data_id": 11},
            data_ref=data_ref,
            logical_id="1_output",
            rt_owner=False,
        )
        formal = deepcopy(rules)
        formal["rules"][0]["operator"]["error_strategy"] = "drop"
        formal["rules"][1]["operator"].update(key_index=None, fixed_value=None, input_type=None, time_format=None)
        self.assertTrue(clean._same_clean_rules(rules["rules"], formal["rules"]))
        formal.update(config_revision=10, deploy_revision=10, desired_status="Running", current_status="Running")
        remote = {
            "kind": "Clean",
            "metadata": {key: self.ref[key] for key in ("tenant", "namespace", "name")},
            "spec": formal,
            "status": {"phase": "Ok"},
        }
        owner = SimpleNamespace(
            bkbase_v4_resources={
                "clean": self.ref,
                "clean_role": "existing",
                "result_table_id": "1_output",
                "result_table": rt_ref,
            }
        )

        def save_binding(instance, patch, *, remove=()):
            instance.bkbase_v4_resources.update(deepcopy(patch))
            for key in remove:
                instance.bkbase_v4_resources.pop(key, None)

        with mock.patch.object(clean, "resource_lock"), mock.patch.object(
            clean, "get_resource_or_none", return_value=remote
        ), mock.patch.object(clean, "update_owner_binding", side_effect=save_binding), mock.patch.object(
            clean.api.bk_base_v4, "clean_create"
        ) as create, mock.patch.object(
            clean.api.bk_base_v4,
            "clean_update",
            side_effect=lambda **payload: {
                "metadata": payload["metadata"],
                "spec": payload["spec"],
                "status": {"phase": "Pending"},
            },
        ) as update, mock.patch(
            "requests.sessions.Session.request", side_effect=AssertionError("Unexpected HTTP")
        ):
            for _ in range(2):
                result = clean.ensure_clean(self.context, owner, rules=deepcopy(rules), rt_ref=rt_ref)
                self.assertEqual(result["task_state"], TaskState.RUNNING)
            create.assert_not_called()
            update.assert_not_called()
            changed = deepcopy(rules)
            changed["rules"][1]["operator"]["key_index"] = ""
            self.assertFalse(clean._same_clean_rules(changed["rules"], formal["rules"]))
            clean.ensure_clean(self.context, owner, rules=changed, rt_ref=rt_ref)
            self.assertEqual(update.call_count, 1)
            self.assertEqual(update.call_args.kwargs["spec"]["rules"][1]["operator"]["key_index"], "")

    def test_owner_and_unknown_guard_before_stop_or_delete(self):
        for role in ("owner", None):
            owner = SimpleNamespace(bkbase_v4_resources={"clean": self.ref, "clean_role": role})
            with mock.patch("services.web.bkbase.clean.api.bk_base_v4.clean_delete") as delete:
                with self.assertRaises(BKBaseSharedResourceProtected):
                    clean.delete_source_clean(self.context, owner)
                delete.assert_not_called()

    def test_explicit_delete_unblocks_failed_clean_for_polling(self):
        remote = {"spec": {"desired_status": "Stopped", "current_status": "Running"}, "status": {"phase": "Ok"}}

        def save_binding(instance, patch, **kwargs):
            instance.bkbase_v4_resources.update(patch)

        for pending_action in (None, "delete"):
            with self.subTest(pending_action=pending_action):
                owner = SimpleNamespace(
                    bkbase_v4_resources={
                        "clean": self.ref,
                        "clean_role": "existing",
                        "pending_action": pending_action,
                        "blocked": True,
                        "poll_count": BKBASE_V4_MAX_POLLS,
                        "clean_message": "previous timeout",
                    }
                )
                with mock.patch("services.web.bkbase.clean.update_owner_binding", side_effect=save_binding), mock.patch(
                    "services.web.bkbase.clean.resource_lock"
                ), mock.patch("services.web.bkbase.clean.get_resource_or_none", return_value=remote), mock.patch(
                    "services.web.bkbase.clean.api.bk_base_v4.clean_delete"
                ) as delete:
                    result = clean.delete_source_clean(self.context, owner)
                delete.assert_not_called()
                self.assertEqual(result["task_state"], TaskState.RUNNING)
                self.assertEqual(owner.bkbase_v4_resources["pending_action"], "delete")
                self.assertFalse(owner.bkbase_v4_resources["blocked"])
                self.assertEqual(owner.bkbase_v4_resources["poll_count"], 0)
                self.assertEqual(owner.bkbase_v4_resources["clean_message"], "")

    def test_inflight_delete_does_not_reset_poll_budget(self):
        owner = SimpleNamespace(
            bkbase_v4_resources={
                "clean": self.ref,
                "clean_role": "existing",
                "pending_action": "delete",
                "blocked": False,
                "poll_count": 7,
            }
        )
        remote = {"spec": {"desired_status": "Stopped", "current_status": "Running"}, "status": {"phase": "Ok"}}
        with mock.patch("services.web.bkbase.clean.update_owner_binding") as save, mock.patch(
            "services.web.bkbase.clean.resource_lock"
        ), mock.patch("services.web.bkbase.clean.get_resource_or_none", return_value=remote):
            clean.delete_source_clean(self.context, owner)
        self.assertEqual(save.call_args.args[1], {"pending_action": "delete"})

    def test_save_does_not_publish_and_does_not_mutate_input(self):
        original = {
            "kind": "Clean",
            "metadata": {"name": "clean_a"},
            "spec": {
                "config_revision": 10,
                "deploy_revision": 9,
                "rules": [],
                "desired_status": "Running",
                "untouched": True,
            },
            "status": {"phase": "Pending"},
        }
        with mock.patch("services.web.bkbase.clean.resource_lock"), mock.patch(
            "services.web.bkbase.clean.api.bk_base_v4.clean_get", return_value=original
        ), mock.patch(
            "services.web.bkbase.clean.api.bk_base_v4.clean_update",
            side_effect=lambda **kw: {"metadata": kw["metadata"], "spec": kw["spec"], "status": {"phase": "Pending"}},
        ) as update:
            result = clean.update_clean(self.context, self.ref, patch={"rules": []}, publish=False)
            payload = update.call_args.kwargs
            self.assertEqual(payload["spec"]["deploy_revision"], 9)
            self.assertGreater(payload["spec"]["config_revision"], 10)
            self.assertTrue(payload["spec"]["untouched"])
            self.assertEqual(original["spec"]["config_revision"], 10)
            self.assertIsNone(result["task_state"])

    def test_republish_stopped_clean_clears_stale_flag_until_ready(self):
        data_ref = {**self.ref, "kind": "DataId", "name": "input_a"}
        rt_ref = {**self.ref, "kind": "ResultTable", "name": "output_a"}
        rules = clean.build_clean_spec(
            {"json_config": self.normal_dataid_config(), "raw_data_id": 11},
            data_ref=data_ref,
            logical_id="1_output",
            rt_owner=False,
        )
        stopped_spec = deepcopy(rules)
        stopped_spec.update(config_revision=10, deploy_revision=10, desired_status="Stopped", current_status="Stopped")
        stopped = {
            "kind": "Clean",
            "metadata": {key: self.ref[key] for key in ("tenant", "namespace", "name")},
            "spec": stopped_spec,
            "status": {"phase": "Ok"},
        }
        owner = SimpleNamespace(
            bkbase_v4_resources={
                "clean": self.ref,
                "clean_role": "existing",
                "result_table_id": "1_output",
                "result_table": rt_ref,
                "clean_ready": False,
                "clean_stopped": True,
                "blocked": False,
            }
        )

        def save_binding(instance, patch, *, remove=()):
            instance.bkbase_v4_resources.update(deepcopy(patch))
            for key in remove:
                instance.bkbase_v4_resources.pop(key, None)

        published = {}

        def update_clean(**payload):
            published.update(payload)
            return {
                "metadata": payload["metadata"],
                "spec": payload["spec"],
                "status": {"phase": "Pending"},
            }

        ready = {
            **deepcopy(stopped),
            "spec": {**deepcopy(stopped_spec), "desired_status": "Running", "current_status": "Running"},
        }
        with mock.patch.object(clean, "resource_lock"), mock.patch.object(
            clean, "update_owner_binding", side_effect=save_binding
        ), mock.patch.object(clean, "get_resource_or_none", side_effect=[stopped, ready]), mock.patch.object(
            clean.api.bk_base_v4, "clean_update", side_effect=update_clean
        ) as update:
            result = clean.ensure_clean(self.context, owner, rules=deepcopy(rules), rt_ref=rt_ref)
            self.assertIsNone(result["task_state"])
            self.assertEqual(update.call_count, 1)
            self.assertNotIn("clean_stopped", owner.bkbase_v4_resources)
            self.assertFalse(owner.bkbase_v4_resources["clean_ready"])
            self.assertEqual(
                clean.clean_state(owner),
                (clean.CLEAN_STATUS_CONFIGURING, ""),
            )

            result = clean.ensure_clean(self.context, owner, rules=deepcopy(rules), rt_ref=rt_ref)
            self.assertEqual(result["task_state"], TaskState.RUNNING)
            self.assertTrue(owner.bkbase_v4_resources["clean_ready"])
            self.assertEqual(clean.clean_state(owner), (clean.CLEAN_STATUS_READY, ""))
            self.assertEqual(update.call_count, 1)

    def test_branch_fanout_and_json_assignment(self):
        config = {
            "extract": {
                "type": "fun",
                "method": "from_json",
                "result": "json_data",
                "args": [],
                "next": {
                    "type": "branch",
                    "next": [
                        {
                            "type": "assign",
                            "subtype": "assign_obj",
                            "assign": [{"key": "user", "assign_to": "user_id", "type": "string"}],
                        },
                        {
                            "type": "assign",
                            "subtype": "assign_obj",
                            "assign": [{"key": "count", "assign_to": "count", "type": "long"}],
                        },
                    ],
                },
            },
            "conf": {},
        }
        self.assertEqual(
            clean.convert_rules(config),
            [
                {"input_id": "__raw_data", "output_id": "json_data", "operator": {"type": "json_de"}},
                {
                    "input_id": "json_data",
                    "output_id": "user_id",
                    "operator": {"type": "assign", "key_index": "user", "output_type": "string"},
                },
                {
                    "input_id": "json_data",
                    "output_id": "count",
                    "operator": {"type": "assign", "key_index": "count", "output_type": "long"},
                },
            ],
        )

    def test_branch_fanout_keeps_inputs_for_valid_and_renamed_intermediate_nodes(self):
        for input_name in ("parsed_json", "parsed json"):
            with self.subTest(input_name=input_name):
                config = {
                    "extract": {
                        "type": "fun",
                        "method": "from_json",
                        "result": input_name,
                        "next": {
                            "type": "branch",
                            "next": [
                                {
                                    "type": "access",
                                    "subtype": "access_obj",
                                    "key": "nested",
                                    "result": "nested value",
                                    "next": {
                                        "type": "assign",
                                        "assign": [{"key": "id", "assign_to": "nested_id", "type": "string"}],
                                    },
                                },
                                {
                                    "type": "assign",
                                    "assign": [{"key": "name", "assign_to": "name", "type": "string"}],
                                },
                            ],
                        },
                    }
                }
                parse, access, nested_assign, parent_assign = clean.convert_rules(config)
                self.assertEqual(parse["input_id"], "__raw_data")
                self.assertEqual(access["input_id"], parse["output_id"])
                self.assertEqual(nested_assign["input_id"], access["output_id"])
                self.assertEqual(parent_assign["input_id"], parse["output_id"])
                self.assertEqual(nested_assign["output_id"], "nested_id")
                self.assertEqual(parent_assign["output_id"], "name")
                if input_name == "parsed_json":
                    self.assertEqual(parse["output_id"], input_name)
                else:
                    self.assertRegex(parse["output_id"], r"^[A-Za-z_][A-Za-z0-9_]*$")
                self.assertRegex(access["output_id"], r"^[A-Za-z_][A-Za-z0-9_]*$")

    def test_configure_keeps_dimension_joins_from_business_rules(self):
        rt = {**self.ref, "kind": "ResultTable", "name": "rt_a"}
        data_id = {**self.ref, "kind": "DataId", "name": "data_a"}
        owner = SimpleNamespace(processing_id=None, collector_plugin_id=7, bkbase_v4_resources={"data_id": data_id})
        joins = [
            {
                "result_table_id": "1_users",
                "join_on": [{"this_field": "username", "target_field": "id"}],
                "select": [{"field_name": "data", "type": "text", "as": "snapshot_user_info"}],
            }
        ]
        with mock.patch("services.web.bkbase.clean.get_bkbase_context", return_value=self.context), mock.patch(
            "services.web.bkbase.clean.CollectorPlugin.objects.get",
            return_value=SimpleNamespace(),
        ), mock.patch.object(clean, "_shared_plugin_table", return_value=("1_logical", rt)), mock.patch(
            "services.web.bkbase.clean.ensure_clean"
        ) as ensure:
            clean.configure_clean(
                owner,
                {"raw_data_id": 11, "result_table_name_alias": "test", "json_config": {"extract": None, "join": joins}},
            )
            self.assertEqual(ensure.call_args.kwargs["rules"]["join"], joins)

    def test_observe_collector_clean_rejects_pending_delete_without_side_effect(self):
        owner = SimpleNamespace(
            pk=1,
            bkbase_v4_resources={"clean": self.ref, "pending_action": "delete", "clean_ready": False},
        )
        with mock.patch.object(clean, "delete_collector") as delete:
            with self.assertRaises(BKBaseResourceMappingError):
                clean.observe_collector_clean(owner)
        delete.assert_not_called()

    def test_v3_start_failure_marks_pending_and_retry_only_restarts(self):
        owner = SimpleNamespace(
            processing_id=None,
            bkbase_table_id=None,
            bkbase_v4_resources={},
            save=mock.Mock(),
        )

        def save_binding(instance, patch, *, remove=()):
            instance.bkbase_v4_resources.update(deepcopy(patch))
            for key in remove:
                instance.bkbase_v4_resources.pop(key, None)
            return instance.bkbase_v4_resources

        with self.settings(BKBASE_API_VERSION="v3"), mock.patch.object(
            clean.api.bk_base,
            "databus_cleans_post",
            return_value={"processing_id": "proc_a", "result_table_id": "rt_a"},
        ) as post, mock.patch.object(clean.api.bk_base, "databus_cleans_put") as put, mock.patch.object(
            clean, "stop_bkbase_clean"
        ) as stop, mock.patch.object(
            clean, "start_bkbase_clean", side_effect=APIRequestError(result="start failed")
        ) as start, mock.patch.object(
            clean, "update_owner_binding", side_effect=save_binding
        ):
            with self.assertRaises(APIRequestError):
                clean.configure_clean(owner, {"raw_data_id": 10})
            self.assertEqual(owner.processing_id, "proc_a")
            self.assertEqual(owner.bkbase_table_id, "rt_a")
            self.assertIs(owner.bkbase_v4_resources.get("v3_clean_start_pending"), True)
            self.assertEqual(owner.bkbase_v4_resources.get("v3_clean_start_message"), "start failed")
            post.assert_called_once()
            put.assert_not_called()
            stop.assert_not_called()
            start.assert_called_once_with("rt_a", "proc_a")

            start.side_effect = None
            start.reset_mock()
            result = clean.configure_clean(owner, {"raw_data_id": 10})
            self.assertEqual(result, {"result_table_id": "rt_a", "processing_id": "proc_a"})
            put.assert_called_once()
            stop.assert_not_called()
            start.assert_called_once_with("rt_a", "proc_a")
            self.assertNotIn("v3_clean_start_pending", owner.bkbase_v4_resources)
            self.assertNotIn("v3_clean_start_message", owner.bkbase_v4_resources)


@override_settings(BKBASE_API_VERSION="v4")
class PluginStorageOrchestrationTests(SimpleTestCase):
    def setUp(self):
        self.plugin = SimpleNamespace(
            pk=1,
            namespace="audit",
            plugin_scene=PluginSceneChoices.COLLECTOR,
            collector_plugin_name_en="plugin_a",
            bkbase_v4_resources={"result_table_id": "1_logical"},
            has_storage=False,
            has_replica_storage=False,
            save=mock.Mock(),
        )
        self.handler = PluginEtlHandler(plugin=self.plugin)
        self.enterContext(
            mock.patch("requests.sessions.Session.request", side_effect=AssertionError("Unexpected HTTP"))
        )
        self.enterContext(mock.patch.object(self.handler, "get_bk_data_id", return_value=11))

        def save_binding(owner, patch, *, remove=()):
            owner.bkbase_v4_resources.update(deepcopy(patch))
            for key in remove:
                owner.bkbase_v4_resources.pop(key, None)
            return owner.bkbase_v4_resources

        self.enterContext(
            mock.patch(
                "services.web.bkbase.clean.update_owner_binding",
                side_effect=save_binding,
            )
        )
        self.clean = self.enterContext(mock.patch("services.web.bkbase.clean.configure_clean"))
        self.enterContext(mock.patch.object(clean, "_verified_result_table_ref"))
        self.storage = self.enterContext(mock.patch("services.web.bkbase.clean.storage_service.configure_storage"))
        self.config = {
            DEFAULT_STORAGE_CONFIG_KEY: 1,
            DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY: {"bkbase_cluster_id": "doris_a"},
        }
        self.enterContext(
            mock.patch(
                "services.web.databus.collector_plugin.handlers.GlobalMetaConfig.get",
                side_effect=lambda key, **kwargs: self.config[key],
            )
        )
        self.enterContext(
            mock.patch(
                "services.web.databus.collector_plugin.handlers.resource.databus.storage.storage_list",
                return_value=[{"cluster_config": {"cluster_id": 1, "custom_option": {"bkbase_cluster_id": "es_a"}}}],
            )
        )

    def test_clean_pending_does_not_configure_storage(self):
        self.clean.return_value = {"task_state": None}

        self.handler.create_or_update()

        self.storage.assert_not_called()
        self.assertFalse(self.plugin.bkbase_v4_resources["ready"])
        self.assertFalse(self.plugin.bkbase_v4_resources["blocked"])
        self.assertFalse(self.plugin.has_storage)

    def test_main_and_replica_must_both_run_before_plugin_ready(self):
        self.clean.return_value = {"task_state": TaskState.RUNNING}
        self.storage.side_effect = [
            {"task_state": TaskState.RUNNING},
            {"task_state": None},
            {"task_state": TaskState.RUNNING},
            {"task_state": TaskState.RUNNING},
        ]

        result = self.handler.create_or_update()
        self.assertFalse(self.plugin.bkbase_v4_resources["ready"])
        self.assertFalse(self.plugin.has_storage)
        self.assertFalse(self.plugin.has_replica_storage)
        self.assertIsNone(result["task_state"])

        self.handler.create_or_update()
        self.assertTrue(self.plugin.bkbase_v4_resources["ready"])
        self.assertTrue(self.plugin.has_storage)
        self.assertTrue(self.plugin.has_replica_storage)
        self.assertEqual(self.plugin.bkbase_v4_resources["poll_count"], 2)
        for main, replica in (
            (self.storage.call_args_list[0], self.storage.call_args_list[1]),
            (self.storage.call_args_list[2], self.storage.call_args_list[3]),
        ):
            self.assertEqual(main.args[1]["storage_type"], "es")
            self.assertEqual(main.args[1]["storage_cluster"], "es_a")
            self.assertEqual(main.kwargs["purpose"], "main")
            self.assertEqual(replica.args[1]["storage_type"], "doris")
            self.assertEqual(replica.args[1]["storage_cluster"], "doris_a")
            self.assertEqual(replica.kwargs["purpose"], "replica")

    def test_without_replica_configuration_only_main_is_required(self):
        self.config[DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY] = None
        self.clean.return_value = {"task_state": TaskState.RUNNING}
        self.storage.return_value = {"task_state": TaskState.RUNNING}

        self.handler.create_or_update()

        self.assertEqual(self.storage.call_count, 1)
        self.assertEqual(self.storage.call_args.kwargs["purpose"], "main")
        self.assertTrue(self.plugin.bkbase_v4_resources["ready"])
        self.assertTrue(self.plugin.has_storage)
        self.assertFalse(self.plugin.has_replica_storage)

    def test_main_pending_keeps_plugin_unready_when_replica_is_running(self):
        self.clean.return_value = {"task_state": TaskState.RUNNING}
        self.storage.side_effect = [
            {"task_state": None},
            {"task_state": TaskState.RUNNING},
        ]

        result = self.handler.create_or_update()

        self.assertIsNone(result["task_state"])
        self.assertFalse(self.plugin.bkbase_v4_resources["ready"])
        self.assertFalse(self.plugin.has_storage)
        self.assertFalse(self.plugin.has_replica_storage)

    def test_failed_replica_blocks_plugin_immediately(self):
        self.clean.return_value = {"task_state": TaskState.RUNNING}
        self.storage.side_effect = [
            {"task_state": TaskState.RUNNING},
            {"task_state": TaskState.FAILED, "message": "replica failed"},
        ]

        self.handler.create_or_update()

        self.assertFalse(self.plugin.bkbase_v4_resources["ready"])
        self.assertTrue(self.plugin.bkbase_v4_resources["blocked"])
        self.assertEqual(self.plugin.bkbase_v4_resources["message"], "replica failed")

    def test_failed_main_blocks_without_configuring_replica(self):
        self.clean.return_value = {"task_state": TaskState.RUNNING}
        self.storage.side_effect = [
            {"task_state": TaskState.FAILED, "message": "main failed"},
            {"task_state": TaskState.RUNNING},
        ]

        self.handler.create_or_update()

        self.assertFalse(self.plugin.bkbase_v4_resources["ready"])
        self.assertTrue(self.plugin.bkbase_v4_resources["blocked"])
        self.assertEqual(self.plugin.bkbase_v4_resources["message"], "main failed")
        self.assertEqual(self.storage.call_count, 1)

    def test_failed_main_is_not_masked_by_replica_error(self):
        self.clean.return_value = {"task_state": TaskState.RUNNING}
        self.storage.side_effect = [
            {"task_state": TaskState.FAILED, "message": "main failed"},
            BKBaseResourceMappingError(message="replica error"),
        ]

        result = self.handler.create_or_update()

        self.assertTrue(self.plugin.bkbase_v4_resources["blocked"])
        self.assertEqual(self.plugin.bkbase_v4_resources["message"], "main failed")
        self.assertEqual(result["task_state"], TaskState.FAILED)
        self.assertEqual(self.storage.call_count, 1)

    def test_failed_clean_blocks_without_configuring_storage(self):
        self.clean.return_value = {"task_state": TaskState.FAILED, "message": "clean failed"}

        self.handler.create_or_update()

        self.storage.assert_not_called()
        self.assertFalse(self.plugin.bkbase_v4_resources["ready"])
        self.assertTrue(self.plugin.bkbase_v4_resources["blocked"])
        self.assertEqual(self.plugin.bkbase_v4_resources["message"], "clean failed")

    def test_pending_operation_blocks_at_poll_limit(self):
        self.plugin.bkbase_v4_resources["poll_count"] = BKBASE_V4_MAX_POLLS - 2
        self.clean.return_value = {"task_state": None}

        self.handler.create_or_update()
        self.assertFalse(self.plugin.bkbase_v4_resources["blocked"])
        self.handler.create_or_update()
        self.assertTrue(self.plugin.bkbase_v4_resources["blocked"])
        self.assertFalse(self.plugin.bkbase_v4_resources["ready"])
        self.assertEqual(self.plugin.bkbase_v4_resources["poll_count"], BKBASE_V4_MAX_POLLS)
        self.assertIn("timed out", self.plugin.bkbase_v4_resources["message"])

    def test_success_at_poll_limit_does_not_block(self):
        self.plugin.bkbase_v4_resources["poll_count"] = BKBASE_V4_MAX_POLLS - 1
        self.clean.return_value = {"task_state": TaskState.RUNNING}
        self.storage.return_value = {"task_state": TaskState.RUNNING}

        self.handler.create_or_update()

        self.assertTrue(self.plugin.bkbase_v4_resources["ready"])
        self.assertFalse(self.plugin.bkbase_v4_resources["blocked"])
