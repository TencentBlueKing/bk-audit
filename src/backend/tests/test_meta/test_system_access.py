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
from unittest import mock

from bk_resource.exceptions import ValidateException

from apps.meta.constants import (
    SystemAuditStatusEnum,
    SystemSourceTypeEnum,
    SystemStageEnum,
)
from apps.meta.models import Action, ResourceType, System
from core.exceptions import ValidationError
from services.web.databus.collector.resources import ToggleJoinDataResource
from services.web.databus.constants import (
    JoinDataType,
    LogReportStatus,
    SnapshotReportStatus,
    SnapshotRunningStatus,
    SystemStatusDetailEnum,
)
from services.web.databus.handler import system_status
from services.web.databus.models import Snapshot
from tests.base import TestCase


class TestSystemAccess(TestCase):
    def create_system(self, instance_id="optional", **fields):
        return self.resource.meta.create_system.request(
            {"namespace": "default", "instance_id": instance_id, "name": instance_id, "managers": ["admin"], **fields}
        )

    def test_optional_call_info(self):
        for instance_id, fields in (("omitted", {}), ("empty", {"clients": [], "callback_url": ""})):
            result = self.create_system(instance_id, **fields)
            system = System.objects.get(system_id=result["system_id"])
            self.assertEqual(system.clients, [])
            self.assertEqual(system.callback_url, "")
            self.assertEqual(system.audit_status, SystemAuditStatusEnum.ACCESSED)
        with self.assertRaises(ValidateException):
            self.create_system(clients=[" "])

    @mock.patch.object(System, "update_join_data")
    def test_edit_call_info(self, refresh):
        result = self.create_system(clients=["app"], callback_url="https://example.com")
        params = {"system_id": result["system_id"], "namespace": "default"}
        update = self.resource.meta.update_system.request
        update({**params, "description": "edited"})
        system = System.objects.get(**params)
        self.assertEqual(system.clients, ["app"])
        self.assertEqual(system.callback_url, "https://example.com")
        snapshot = Snapshot.objects.create(system_id=system.system_id, resource_type_id="host")
        clear = {**params, "clients": [], "callback_url": ""}
        for status in (SnapshotRunningStatus.RUNNING, SnapshotRunningStatus.PREPARING):
            snapshot.status = status
            snapshot.save()
            with self.assertRaises(ValidationError):
                update(clear)
            system.refresh_from_db()
            self.assertEqual(system.callback_url, "https://example.com")
            self.assertEqual(system.clients, ["app"])
        snapshot.status = SnapshotRunningStatus.CLOSED
        snapshot.save()
        update(clear)
        system.refresh_from_db()
        self.assertEqual(system.clients, [])
        self.assertEqual(system.callback_url, "")
        refresh.assert_not_called()
        update({**params, "callback_url": "https://new.example.com"})
        refresh.assert_called_once()

    @mock.patch("requests.session")
    def test_missing_callback_skips_schema_and_blocks_pull(self, session):
        system_id = self.create_system()["system_id"]
        ResourceType.objects.create(
            system_id=system_id, resource_type_id="host", unique_id=f"{system_id}:host", name="host", path="/host"
        )
        for url in ("", None):
            System.objects.filter(system_id=system_id).update(callback_url=url)
            self.assertEqual(self.resource.meta.resource_type_schema(system_id=system_id, resource_type_id="host"), [])
            with self.assertRaises(ValidationError):
                ToggleJoinDataResource().pre_check(system_id, "host", JoinDataType.ASSET)
        session.assert_not_called()

    @mock.patch("services.web.databus.handler.system_status.resource", mock.Mock())
    def test_optional_model_status(self):
        log, asset, detail, stage = LogReportStatus, SnapshotReportStatus, SystemStatusDetailEnum, SystemStageEnum
        collector = system_status.resource.databus.collector
        system = System.objects.create(
            system_id="optional",
            instance_id="optional",
            namespace="default",
            source_type=SystemSourceTypeEnum.IAM_V4,
            audit_status=SystemAuditStatusEnum.PENDING,
        )

        def check(log_status, asset_status, expected, expected_stage, has_model):
            collector.bulk_system_collectors_status.return_value = {
                system.system_id: {"status": log_status.value, "collector_count": int(log_status != log.UNSET)}
            }
            collector.bulk_system_snapshots_status.return_value = {system.system_id: {"status": asset_status.value}}
            result = system_status.fetch_system_status(system.namespace, [system.system_id])[system.system_id]
            self.assertEqual(result["system_status"], expected.system_status().value)
            self.assertEqual(result["system_status_msg"], str(expected.label))
            self.assertEqual(result["system_stage"], expected_stage.value)
            self.assertEqual(result["has_permission_model"], has_model)

        check(log.UNSET, asset.UNSET, detail.PENDING, stage.PENDING, False)
        system.audit_status = SystemAuditStatusEnum.ACCESSED
        system.save()
        check(log.UNSET, asset.UNSET, detail.NO_LOG_REPORT, stage.COLLECTOR, False)
        check(log.NORMAL, asset.UNSET, detail.NORMAL, stage.COMPLETED, False)
        check(log.NODATA, asset.UNSET, detail.LOG_NO_DATA, stage.COMPLETED, False)
        check(log.NORMAL, asset.ABNORMAL, detail.ASSET_ABNORMAL, stage.COMPLETED, False)
        system.callback_url = "https://example.com"
        system.save()
        Action.objects.create(system_id=system.system_id, action_id="view", unique_id="optional:view", name="view")
        check(log.NORMAL, asset.UNSET, detail.NORMAL, stage.COMPLETED, True)
        ResourceType.objects.create(
            system_id=system.system_id, resource_type_id="host", unique_id="optional:host", name="host"
        )
        check(log.NORMAL, asset.UNSET, detail.NO_ASSET_REPORT, stage.COMPLETED, True)
        check(log.NODATA, asset.UNSET, detail.LOG_NO_DATA, stage.COMPLETED, True)
        check(log.NORMAL, asset.NORMAL, detail.NORMAL, stage.COMPLETED, True)
        system.callback_url = ""
        system.save()
        check(log.NORMAL, asset.UNSET, detail.NORMAL, stage.COMPLETED, True)
