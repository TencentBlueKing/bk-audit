# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on
an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

from services.web.bkbase.constants import TaskState
from services.web.databus.constants import CustomTypeEnum
from services.web.databus.models import CollectorConfig

CLEAN_REF = {"kind": "Clean", "tenant": "test", "namespace": "audit", "name": "c_ready"}
READY_V4_BINDING = {"clean": CLEAN_REF, "clean_ready": True}


def _collector(**kwargs):
    collector_config_id = kwargs.pop("collector_config_id")
    defaults = {
        "system_id": "api_push_system",
        "bk_biz_id": 2,
        "bk_data_id": 1000 + collector_config_id,
        "collector_plugin_id": 1,
        "collector_config_id": collector_config_id,
        "collector_config_name": f"api_push_{collector_config_id}",
        "collector_config_name_en": f"api_push_{collector_config_id}",
        "custom_type": CustomTypeEnum.OTLP_LOG.value,
    }
    defaults.update(kwargs)
    return CollectorConfig.objects.create(**defaults)


def _run(*args):
    stdout = StringIO()
    error = None
    try:
        call_command("rerun_api_push_etl", *args, stdout=stdout)
    except Exception as caught:
        error = caught
    return stdout.getvalue(), error


@override_settings(BKBASE_API_VERSION="v3")
class RerunApiPushEtlCommandTests(TestCase):
    def test_v3_list_uses_processing_fields_and_list_does_not_rerun(self):
        incomplete = _collector(collector_config_id=11)
        _collector(collector_config_id=12, processing_id="proc", bkbase_table_id="")
        _collector(collector_config_id=13, processing_id="proc", bkbase_table_id="table")
        _collector(collector_config_id=14, custom_type=CustomTypeEnum.LOG.value)
        _collector(collector_config_id=15, bkbase_v4_resources={"clean": CLEAN_REF})

        with mock.patch(
            "services.web.databus.management.commands.rerun_api_push_etl.create_api_push_etl"
        ) as create_etl:
            output, error = _run("--list", "--collector-config-id", str(incomplete.collector_config_id))

        self.assertIsNone(error)
        create_etl.assert_not_called()
        self.assertIn("api_push_11", output)
        self.assertIn("api_push_12", output)
        self.assertNotIn("api_push_13", output)
        self.assertNotIn("api_push_14", output)
        self.assertIn("api_push_15", output)
        self.assertIn("共 3 个待处理采集项", output)

    def test_v3_rerun_succeeds_only_after_both_ids_are_written(self):
        collector = _collector(collector_config_id=21)

        def write_ids(collector_config_id):
            CollectorConfig.objects.filter(collector_config_id=collector_config_id).update(
                bkbase_v4_resources={"clean": CLEAN_REF}
            )

        with mock.patch(
            "services.web.databus.management.commands.rerun_api_push_etl.create_api_push_etl", side_effect=write_ids
        ):
            output, error = _run("--collector-config-id", str(collector.collector_config_id))
        self.assertIsInstance(error, CommandError)
        self.assertIn("仍不完整", str(error))
        self.assertNotIn("清洗已补", output)

        def write_v3(collector_config_id):
            CollectorConfig.objects.filter(collector_config_id=collector_config_id).update(
                processing_id="proc_21", bkbase_table_id="table_21"
            )

        with mock.patch(
            "services.web.databus.management.commands.rerun_api_push_etl.create_api_push_etl", side_effect=write_v3
        ):
            output, error = _run("--collector-config-id", str(collector.collector_config_id))
        self.assertIsNone(error)
        self.assertIn("清洗已补", output)
        self.assertIn("proc_21", output)
        self.assertIn("table_21", output)

    def test_v3_list_marks_created_but_not_started_collector(self):
        _collector(collector_config_id=22, processing_id="proc", bkbase_table_id="table")
        _collector(
            collector_config_id=23,
            processing_id="proc",
            bkbase_table_id="table",
            bkbase_v4_resources={"v3_clean_start_pending": True},
        )

        output, error = _run("--list")

        self.assertIsNone(error)
        self.assertNotIn("api_push_22", output)
        self.assertIn("api_push_23", output)
        self.assertIn("v3_clean_start_pending", output)
        self.assertIn("共 1 个待处理采集项", output)

    def test_v3_rerun_failure_does_not_report_success(self):
        collector = _collector(collector_config_id=24)

        def fail_after_create(collector_config_id):
            CollectorConfig.objects.filter(collector_config_id=collector_config_id).update(
                processing_id="proc_24",
                bkbase_table_id="table_24",
                bkbase_v4_resources={"v3_clean_start_pending": True, "v3_clean_start_message": "start failed"},
            )

        with mock.patch(
            "services.web.databus.management.commands.rerun_api_push_etl.create_api_push_etl",
            side_effect=fail_after_create,
        ):
            output, error = _run("--collector-config-id", str(collector.collector_config_id))

        self.assertIsInstance(error, CommandError)
        self.assertIn("仍不完整", str(error))
        self.assertIn("v3_clean_start_pending=True", str(error))
        self.assertIn("start failed", str(error))
        self.assertNotIn("清洗已补", output)

    @override_settings(BKBASE_API_VERSION="v4")
    def test_v4_list_uses_clean_binding_and_ignores_empty_v3_fields(self):
        _collector(collector_config_id=31, bkbase_v4_resources=READY_V4_BINDING)
        pending = _collector(
            collector_config_id=32,
            processing_id="legacy_proc",
            bkbase_table_id="legacy_table",
            bkbase_v4_resources={"clean": CLEAN_REF, "clean_ready": False, "clean_pending_create": True},
        )
        _collector(collector_config_id=33, bkbase_v4_resources={})
        _collector(collector_config_id=34, custom_type=CustomTypeEnum.LOG.value, bkbase_v4_resources={})
        _collector(
            collector_config_id=35,
            bkbase_v4_resources={"clean": CLEAN_REF, "clean_ready": False},
        )

        output, error = _run("--list")
        self.assertIsNone(error)
        self.assertNotIn("api_push_31", output)
        self.assertIn(pending.collector_config_name, output)
        self.assertIn("api_push_33", output)
        self.assertNotIn("api_push_34", output)
        self.assertIn("api_push_35", output)
        self.assertIn("clean_ready", output)
        self.assertIn("clean_pending_create", output)
        self.assertIn("共 3 个待处理采集项", output)

    @override_settings(BKBASE_API_VERSION="v4")
    def test_v4_rejected_create_is_distinguished_and_not_retried(self):
        rejection = {"code": "1500102", "detail": "invalid old field mapping"}
        collector = _collector(
            collector_config_id=36,
            bkbase_v4_resources={
                "clean": CLEAN_REF,
                "clean_ready": False,
                "clean_pending_create": True,
                "clean_create_rejection": rejection,
            },
        )
        with mock.patch(
            "services.web.databus.management.commands.rerun_api_push_etl.create_api_push_etl"
        ) as create_etl:
            output, error = _run("--list")
            self.assertIsNone(error)
            self.assertIn("api_push_36", output)
            self.assertIn("clean_create_rejection", output)
            self.assertIn("1500102", output)
            self.assertIn("清洗编辑入口", output)
            output, error = _run("--collector-config-id", str(collector.collector_config_id))
        self.assertIsInstance(error, CommandError)
        self.assertIn("清洗编辑入口", str(error))
        create_etl.assert_not_called()
        self.assertNotIn("清洗已补", output)

    @override_settings(BKBASE_API_VERSION="v4")
    def test_v4_created_not_ready_observes_without_overwriting_rules_or_restarting(self):
        collector = _collector(
            collector_config_id=39,
            fields=[{"field_name": "custom_field"}],
            etl_config="bk_log_json",
            etl_params={"custom": True},
            bkbase_v4_resources={"clean": CLEAN_REF, "clean_ready": False},
        )
        remote = {
            "kind": "Clean",
            "metadata": {"name": "c_ready"},
            "spec": {
                "desired_status": "Running",
                "current_status": "Pending",
                "rules": [{"input_id": "__raw_data", "output_id": "custom_field"}],
            },
            "status": {"phase": "Pending"},
        }
        with mock.patch(
            "services.web.databus.management.commands.rerun_api_push_etl.create_api_push_etl"
        ) as create_etl, mock.patch(
            "services.web.bkbase.clean.get_bkbase_context",
            return_value={"version": "v4", "tenant": "test", "namespace": "audit"},
        ), mock.patch(
            "services.web.bkbase.clean.api.bk_base_v4.clean_get", return_value=remote
        ) as clean_get, mock.patch(
            "services.web.bkbase.clean.api.bk_base_v4.clean_update"
        ) as clean_update:
            output, error = _run("--collector-config-id", str(collector.collector_config_id))

        self.assertIsInstance(error, CommandError)
        self.assertIn("已创建但尚未就绪", str(error))
        create_etl.assert_not_called()
        clean_get.assert_called_once()
        clean_update.assert_not_called()
        collector.refresh_from_db()
        self.assertEqual(collector.fields, [{"field_name": "custom_field"}])
        self.assertEqual(collector.etl_params, {"custom": True})
        self.assertFalse(collector.bkbase_v4_resources["clean_ready"])
        self.assertNotIn("清洗已补", output)

    @override_settings(BKBASE_API_VERSION="v4")
    def test_v4_migrated_stopped_clean_is_not_restarted(self):
        collector = _collector(
            collector_config_id=40,
            fields=[{"field_name": "custom_field"}],
            etl_config="bk_log_json",
            etl_params={"custom": True},
            bkbase_v4_resources={
                "clean": CLEAN_REF,
                "clean_ready": False,
                "migration_import": {"owner": "collector"},
            },
        )
        with mock.patch(
            "services.web.databus.management.commands.rerun_api_push_etl.create_api_push_etl"
        ) as create_etl, mock.patch(
            "services.web.bkbase.clean.get_bkbase_context",
            return_value={"version": "v4", "tenant": "test", "namespace": "audit"},
        ), mock.patch(
            "services.web.bkbase.resource_migration.observe_imported_resource",
            return_value={"task_state": TaskState.STOPPED.value, "message": "imported stopped"},
        ) as observe, mock.patch(
            "services.web.bkbase.clean.api.bk_base_v4.clean_update"
        ) as clean_update:
            output, error = _run("--collector-config-id", str(collector.collector_config_id))

        self.assertIsInstance(error, CommandError)
        self.assertIn("已创建但尚未就绪", str(error))
        create_etl.assert_not_called()
        observe.assert_called_once()
        clean_update.assert_not_called()
        collector.refresh_from_db()
        self.assertEqual(collector.fields, [{"field_name": "custom_field"}])
        self.assertEqual(collector.etl_params, {"custom": True})
        self.assertFalse(collector.bkbase_v4_resources["clean_ready"])
        self.assertNotIn("清洗已补", output)

    @override_settings(BKBASE_API_VERSION="v4")
    def test_pending_delete_collector_is_not_listed_or_rerun(self):
        collector = _collector(
            collector_config_id=43,
            bkbase_v4_resources={
                "clean": CLEAN_REF,
                "clean_ready": False,
                "pending_action": "delete",
            },
        )
        with mock.patch(
            "services.web.databus.management.commands.rerun_api_push_etl.create_api_push_etl"
        ) as create_etl, mock.patch("services.web.bkbase.clean.delete_collector") as delete, mock.patch(
            "services.web.bkbase.clean.api.bk_base_v4.clean_get"
        ) as clean_get, mock.patch(
            "services.web.bkbase.clean.api.bk_base_v4.clean_update"
        ) as clean_update:
            output, error = _run("--list")
            self.assertIsNone(error)
            self.assertNotIn("api_push_43", output)
            self.assertIn("无清洗未完成的 API PUSH 采集项", output)
            output, error = _run("--collector-config-id", str(collector.collector_config_id))

        self.assertIsInstance(error, CommandError)
        self.assertIn("正在删除", str(error))
        create_etl.assert_not_called()
        delete.assert_not_called()
        clean_get.assert_not_called()
        clean_update.assert_not_called()
        self.assertNotIn("清洗已补", output)
        collector.refresh_from_db()
        self.assertEqual(collector.bkbase_v4_resources["pending_action"], "delete")

    @override_settings(BKBASE_API_VERSION="v4")
    def test_rerun_skips_already_complete_collector(self):
        collector = _collector(collector_config_id=37, bkbase_v4_resources=READY_V4_BINDING)
        with mock.patch(
            "services.web.databus.management.commands.rerun_api_push_etl.create_api_push_etl"
        ) as create_etl:
            output, error = _run("--collector-config-id", str(collector.collector_config_id))
        self.assertIsNone(error)
        self.assertIn("跳过补跑", output)
        create_etl.assert_not_called()

    @override_settings(BKBASE_API_VERSION="v3")
    def test_v3_rerun_skips_already_complete_collector(self):
        collector = _collector(collector_config_id=38, processing_id="proc_38", bkbase_table_id="table_38")
        with mock.patch(
            "services.web.databus.management.commands.rerun_api_push_etl.create_api_push_etl"
        ) as create_etl:
            output, error = _run("--collector-config-id", str(collector.collector_config_id))
        self.assertIsNone(error)
        self.assertIn("跳过补跑", output)
        create_etl.assert_not_called()

    @override_settings(BKBASE_API_VERSION="v4")
    def test_v4_rerun_succeeds_when_clean_is_confirmed(self):
        collector = _collector(collector_config_id=41, processing_id="proc", bkbase_table_id="table")

        def write_pending(collector_config_id):
            CollectorConfig.objects.filter(collector_config_id=collector_config_id).update(
                processing_id="proc",
                bkbase_table_id="table",
                bkbase_v4_resources={"clean": CLEAN_REF, "clean_pending_create": True},
            )

        with mock.patch(
            "services.web.databus.management.commands.rerun_api_push_etl.create_api_push_etl", side_effect=write_pending
        ):
            _, error = _run("--collector-config-id", str(collector.collector_config_id))
        self.assertIsInstance(error, CommandError)
        self.assertIn("clean_pending_create=True", str(error))

        def write_clean(collector_config_id):
            CollectorConfig.objects.filter(collector_config_id=collector_config_id).update(
                processing_id=None,
                bkbase_table_id=None,
                bkbase_v4_resources=READY_V4_BINDING,
            )

        with mock.patch(
            "services.web.databus.management.commands.rerun_api_push_etl.create_api_push_etl", side_effect=write_clean
        ):
            output, error = _run("--collector-config-id", str(collector.collector_config_id))
        self.assertIsNone(error)
        self.assertIn("清洗已补", output)
        self.assertIn("c_ready", output)

    @override_settings(BKBASE_API_VERSION="v4")
    def test_list_with_collector_id_does_not_rerun(self):
        collector = _collector(collector_config_id=51)
        with mock.patch(
            "services.web.databus.management.commands.rerun_api_push_etl.create_api_push_etl"
        ) as create_etl:
            output, error = _run("--collector-config-id", str(collector.collector_config_id), "--list")
        self.assertIsNone(error)
        create_etl.assert_not_called()
        self.assertIn("api_push_51", output)
