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

import pytest
from blueapps.core.celery import celery_app

from apps.meta.constants import SystemSourceTypeEnum
from apps.meta.models import Action, ResourceType, ResourceTypeActionRelation, System
from apps.meta.tasks import sync_iam_systems, sync_system_paas_info
from core.testing import assert_list_contains
from tests.base import TestCase
from tests.conftest import (
    mock_bk_paas_uni_apps_query,
    mock_iam_get_system_info,
    mock_iam_get_system_roles,
    mock_iam_get_systems,
    mock_iam_v4_list_system,
    mock_iam_v4_retrieve_system,
)
from tests.test_meta.constants import (
    ADD_CUSTOM_SYSTEMS,
    AUDIT_CUSTOM_SYSTEM,
    EXPECT_IAM_SYSTEMS,
)


@pytest.mark.django_db(transaction=True)
class TestSyncIamSystems(TestCase):
    """
    测试同步 IAM 系统
    1. 测试同步 IAM V3 和 V4 的系统数据正常
    2. 测试本地编辑系统，删除，新增系统后，同步后数据正常
    3. 测试并发同步
    """

    def mock_api(self):
        self.mock_iam_get_systems = mock_iam_get_systems().start()
        self.mock_iam_get_system_roles = mock_iam_get_system_roles().start()
        self.mock_iam_get_system_info = mock_iam_get_system_info().start()
        self.mock_iam_v4_list_system = mock_iam_v4_list_system().start()
        self.mock_iam_v4_retrieve_system = mock_iam_v4_retrieve_system().start()
        self.mock_bk_paas_uni_apps_query = mock_bk_paas_uni_apps_query().start()

    def setUp(self):
        super().setUp()
        # 初始创建测试系统
        self.mock_api()
        self.orig_eager = celery_app.conf.task_always_eager
        celery_app.conf.task_always_eager = True

    def tearDown(self):
        super().tearDown()
        mock.patch.stopall()
        celery_app.conf.task_always_eager = self.orig_eager

    def _get_system_data(self):
        """获取格式化后的系统数据"""
        return list(System.objects.all().values().order_by('-system_id'))

    def sync_system(self):
        """同步系统"""
        sync_iam_systems()
        sync_system_paas_info()

    def test_v4_sync_does_not_contact_v3(self):
        with self.settings(IAM_PERMISSION_BACKEND="v4"), mock.patch(
            "apps.meta.tasks.IAMV3SystemSyncer"
        ) as v3, mock.patch("apps.meta.tasks.IAMV4SystemSyncer") as v4:
            sync_iam_systems()
        v3.assert_not_called()
        v4.return_value.sync_systems.assert_called_once_with()
        v4.return_value.sync_system_infos.assert_called_once_with()
        v4.return_value.sync_resources_actions.assert_called_once_with()

    def test_sync_systems(self):
        """测试同步IAM V3系统"""
        # 1. 测试同步正常
        self.sync_system()
        actual = self._get_system_data()
        assert_list_contains(actual, EXPECT_IAM_SYSTEMS)
        # 2. 修改本地系统后同步后正常
        system = System.objects.get(system_id="test_system")
        system.name = "Modified System"
        system.save(update_fields=['name'])
        self.sync_system()
        actual = self._get_system_data()
        assert_list_contains(actual, EXPECT_IAM_SYSTEMS)
        # 3. 删除系统后同步后正常
        system.delete()
        self.sync_system()
        actual = self._get_system_data()
        assert_list_contains(actual, EXPECT_IAM_SYSTEMS)
        # 4. 新增系统后同步后正常
        new_system: System = System.objects.create(
            instance_id="new_system", source_type=SystemSourceTypeEnum.IAM_V3.value, name="New System"
        )
        ResourceType.objects.create(
            system_id=new_system.system_id,
            resource_type_id="new_resource_type",
            name="New Resource Type",
            description="New Resource Type Description",
        )
        Action.objects.create(
            system_id=new_system.system_id,
            action_id="new_action",
            name="New Action",
            description="New Action Description",
        )
        self.sync_system()
        actual = self._get_system_data()
        assert_list_contains(actual, EXPECT_IAM_SYSTEMS)
        # 5. 新增自定义系统后同步后仍然保留
        System.objects.create(**AUDIT_CUSTOM_SYSTEM)
        self.sync_system()
        actual = self._get_system_data()
        assert_list_contains(actual, ADD_CUSTOM_SYSTEMS)
        # 6. 修改自定义字段后同步不会被覆盖
        system = System.objects.get(system_id="test_system")
        system.managers = ["modify_manager"]
        system.save(update_fields=['managers'])
        self.sync_system()
        system.refresh_from_db()
        self.assertEqual(system.managers, ["modify_manager"])

    def test_sync_iam_systems_missing_ancestor_does_not_raise(self):
        """缺失祖先若仍冒出同步器，按普通同步错误记录，不再单独吞掉。"""
        from apps.meta.models import ResourceTypeMissingAncestor

        exc = ResourceTypeMissingAncestor(system_id="sys_a", resource_type_id="scene", ancestor="space")
        with mock.patch("apps.meta.tasks.IAMV3SystemSyncer") as v3_syncer, mock.patch(
            "apps.meta.tasks.IAMV4SystemSyncer"
        ) as v4_syncer, mock.patch("apps.meta.tasks.logger") as logger_mock:
            # 任务用类的 __name__ 记日志；MagicMock 默认没有该属性，访问时会再抛 AttributeError。
            v3_syncer.__name__ = "IAMV3SystemSyncer"
            v4_syncer.__name__ = "IAMV4SystemSyncer"
            v4_syncer.return_value.sync_resources_actions.side_effect = exc
            sync_iam_systems()
        logger_mock.error.assert_called_once()
        self.assertIn("IAMV4SystemSyncer", logger_mock.error.call_args.args[0])
        logger_mock.warning.assert_not_called()

    def test_sync_tree_missing_ancestor_raises_specific_error(self):
        """缺失祖先时保存资源类型抛专用异常，由同步器回滚并跳过该系统。"""
        from apps.meta.models import ResourceTypeMissingAncestor

        system = System.objects.create(
            namespace=self.namespace,
            source_type=SystemSourceTypeEnum.IAM_V4.value,
            instance_id="missing_ancestor_system",
            name="Missing Ancestor System",
        )
        with self.assertRaises(ResourceTypeMissingAncestor):
            ResourceType.objects.create(
                system_id=system.system_id,
                resource_type_id="child_resource",
                name="Child Resource",
                ancestor=["space"],
            )

    def test_sync_systems_deletes_related_resources_and_actions(self):
        """同步删除下线系统时同步清理其资源、操作和关联关系"""
        stale_system = System.objects.create(
            namespace=self.namespace,
            source_type=SystemSourceTypeEnum.IAM_V4.value,
            instance_id="cmdb_inspection",
            name="CMDB 巡检",
        )
        ResourceType.objects.create(system_id=stale_system.system_id, resource_type_id="biz", name="业务")
        Action.objects.create(system_id=stale_system.system_id, action_id="view_biz", name="查看业务")
        ResourceTypeActionRelation.objects.create(
            system_id=stale_system.system_id,
            resource_type_id="biz",
            action_id="view_biz",
        )

        self.sync_system()

        self.assertFalse(System.objects.filter(system_id=stale_system.system_id).exists())
        self.assertFalse(ResourceType.objects.filter(system_id=stale_system.system_id).exists())
        self.assertFalse(Action.objects.filter(system_id=stale_system.system_id).exists())
        self.assertFalse(ResourceTypeActionRelation.objects.filter(system_id=stale_system.system_id).exists())
