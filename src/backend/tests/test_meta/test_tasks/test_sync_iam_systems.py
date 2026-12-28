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
import json
from unittest import mock

import pytest
import requests
from blueapps.core.celery import celery_app
from django.test import SimpleTestCase, override_settings

from api.bk_iam_v4.default import ListSystemResource, RetrieveSystemResource
from apps.meta.constants import SystemSourceTypeEnum
from apps.meta.handlers.system_sync import IamSystemSyncer
from apps.meta.models import Action, ResourceType, ResourceTypeActionRelation, System
from apps.meta.tasks import sync_iam_systems, sync_system_paas_info
from core.tenant import get_admin_username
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
            # 任务用类的 __name__ 记日志；MagicMock 默认无该属性，访问时会再抛 AttributeError。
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

    def test_sync_resources_actions_isolates_missing_ancestor_and_orders_parents_first(self):
        """真实同步器应只回滚缺祖先系统，正常系统父节点先落库，并去重告警。"""
        bad_system = System.objects.create(
            namespace=self.namespace,
            source_type=SystemSourceTypeEnum.IAM_V4.value,
            instance_id="isolation_bad_system",
            name="Isolation Bad System",
        )
        good_system = System.objects.create(
            namespace=self.namespace,
            source_type=SystemSourceTypeEnum.IAM_V4.value,
            instance_id="isolation_good_system",
            name="Isolation Good System",
        )
        ResourceType.objects.create(
            system_id=bad_system.system_id, resource_type_id="keep_resource", name="Keep Resource"
        )
        Action.objects.create(system_id=bad_system.system_id, action_id="keep_action", name="Keep Action")
        ResourceTypeActionRelation.objects.create(
            system_id=bad_system.system_id,
            resource_type_id="keep_resource",
            action_id="keep_action",
        )

        class _NoopSyncer:
            def sync_systems(self):
                pass

            def sync_system_infos(self):
                pass

            def sync_resources_actions(self):
                pass

        class _IsolationSyncer(IamSystemSyncer):
            source_type = SystemSourceTypeEnum.IAM_V4
            system_info_fields = []
            action_fields = ["name", "name_en"]
            resource_type_fields = ["name", "name_en", "ancestors"]
            responses = {}

            def get_iam_systems(self):
                return {}

            def get_system_info_map(self, instance_ids):
                return {}

            def get_resources_actions(self, instance_ids):
                return self.responses

            def sync_systems(self):
                pass

            def sync_system_infos(self):
                pass

        _IsolationSyncer.responses = {
            bad_system.instance_id: {
                "resource_types": [
                    {
                        "id": "missing_child",
                        "name": "Missing Child",
                        "name_en": "missing_child",
                        "ancestors": ["missing_parent"],
                    }
                ],
                "actions": [{"id": "bad_new_action", "name": "Bad New Action", "name_en": "bad_new_action"}],
            },
            good_system.instance_id: {
                "resource_types": [
                    {
                        "id": "child",
                        "name": "Child",
                        "name_en": "child",
                        "ancestors": ["parent"],
                    },
                    {
                        "id": "parent",
                        "name": "Parent",
                        "name_en": "parent",
                        "ancestors": [],
                    },
                ],
                "actions": [{"id": "good_action", "name": "Good Action", "name_en": "good_action"}],
            },
        }
        seen = set()

        def cache_add(key, value, timeout=None):
            if key in seen:
                return False
            seen.add(key)
            return True

        with mock.patch("apps.meta.tasks.IAMV3SystemSyncer", _NoopSyncer), mock.patch(
            "apps.meta.tasks.IAMV4SystemSyncer", _IsolationSyncer
        ), mock.patch("apps.meta.tasks.logger") as task_logger, mock.patch(
            "apps.meta.handlers.system_sync.logger"
        ) as sync_logger, mock.patch(
            "apps.meta.handlers.system_sync.cache.add", side_effect=cache_add
        ):
            sync_iam_systems()
            sync_iam_systems()

        task_logger.error.assert_not_called()
        self.assertEqual(sync_logger.warning.call_count, 1)
        warning_args = sync_logger.warning.call_args.args
        self.assertIn(bad_system.system_id, warning_args)
        self.assertIn("missing_parent", warning_args)

        self.assertTrue(
            ResourceType.objects.filter(system_id=bad_system.system_id, resource_type_id="keep_resource").exists()
        )
        self.assertTrue(Action.objects.filter(system_id=bad_system.system_id, action_id="keep_action").exists())
        self.assertTrue(
            ResourceTypeActionRelation.objects.filter(
                system_id=bad_system.system_id, resource_type_id="keep_resource", action_id="keep_action"
            ).exists()
        )
        self.assertFalse(Action.objects.filter(system_id=bad_system.system_id, action_id="bad_new_action").exists())
        self.assertFalse(
            ResourceType.objects.filter(system_id=bad_system.system_id, resource_type_id="missing_child").exists()
        )
        parent = ResourceType.objects.get(system_id=good_system.system_id, resource_type_id="parent")
        child = ResourceType.objects.get(system_id=good_system.system_id, resource_type_id="child")
        self.assertEqual(child.ancestor, ["parent"])
        self.assertEqual(child.tree_node.get_parent().related.pk, parent.pk)
        self.assertTrue(Action.objects.filter(system_id=good_system.system_id, action_id="good_action").exists())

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


MOCK_ADMIN_USERNAME = "mock_bk_admin"


@override_settings(
    BKPAAS_MULTI_TENANT_MODE=True,
    BK_TENANT_ID="tencent",
    BKIAM_APIGW_NAME="tenant-iam",
    # 多租户独立部署：按部署形态关闭旧平台鉴权
    BK_RESOURCE={
        "PLATFORM_AUTH_ENABLED": False,
        "PLATFORM_AUTH_ACCESS_USERNAME": "",
        "PLATFORM_AUTH_ACCESS_TOKEN": "",
    },
)
class TestSyncIamV4SystemsUsesAdminIdentityWithoutWebRequest(TestCase):
    """多租户下，后台系统同步（无登录用户）以应用凭据出站，不借用登录用户或旧平台账号。"""

    def _patch_transport(self, endpoint, payload):
        """只 mock 传输层，让鉴权分支（add_esb_info_before_request）真实执行。"""
        method = "get" if endpoint.method == "GET" else "request"

        def fake_send(*args, **kwargs):
            response = requests.Response()
            response.status_code = 200
            # SDK 标准响应格式，parse_response 会取其中 data
            response._content = json.dumps({"result": True, "code": 0, "data": payload}).encode()
            return response

        return mock.patch.object(endpoint.session, method, side_effect=fake_send)

    def _patch_admin_lookup(self):
        """固定管理员解析结果：不触虚拟用户网关，且断言使用独立期望值。"""
        return mock.patch("core.bk_api_base.get_admin_username", return_value=MOCK_ADMIN_USERNAME)

    def test_list_system_uses_admin_identity_without_web_request(self):
        endpoint = ListSystemResource()
        payload = [{"id": "test_system", "name": "IAM V4 测试系统"}]

        with self._patch_admin_lookup():
            with self._patch_transport(endpoint, payload) as transport:
                endpoint.request({"page": 1, "page_size": 1})

        headers = transport.call_args.kwargs["headers"]
        auth = json.loads(headers["x-bkapi-authorization"])
        self.assertEqual(headers["X-Bk-Tenant-Id"], "tencent")
        # 后台应用身份：仅以应用凭据出站，不携带任何用户账号
        self.assertNotIn("bk_username", auth)
        self.assertNotIn("bk_token", auth)
        self.assertNotIn("access_token", auth)

    def test_retrieve_system_uses_admin_identity_without_web_request(self):
        endpoint = RetrieveSystemResource()
        payload = {"id": "test_system", "name": "IAM V4 测试系统", "system_info": {}}

        with self._patch_admin_lookup():
            with self._patch_transport(endpoint, payload) as transport:
                endpoint.request({"system_id": "test_system"})

        headers = transport.call_args.kwargs["headers"]
        auth = json.loads(headers["x-bkapi-authorization"])
        self.assertEqual(headers["X-Bk-Tenant-Id"], "tencent")
        self.assertNotIn("bk_username", auth)
        self.assertNotIn("bk_token", auth)
        self.assertNotIn("access_token", auth)


ADMIN_FROM_VIRTUAL_USER = "bk_admin_from_lookup"


@override_settings(
    BKPAAS_MULTI_TENANT_MODE=True,
    BK_TENANT_ID="tencent",
    BKIAM_APIGW_NAME="tenant-iam",
    BK_USER_APIGW_NAME="tenant-bkuser",
    APP_CODE="review_app",
    SECRET_KEY="review_secret",
    # 多租户独立部署：按部署形态关闭旧平台鉴权，保留无登录用户/无管理员缓存的真实条件
    BK_RESOURCE={
        "PLATFORM_AUTH_ENABLED": False,
        "PLATFORM_AUTH_ACCESS_USERNAME": "",
        "PLATFORM_AUTH_ACCESS_TOKEN": "",
    },
)
class TestSyncIamV4SystemsWithoutAdminCache(SimpleTestCase):
    """复审回归：多租户独立部署下，定时同步不依赖虚拟用户查询或旧平台凭据。

    保留无登录用户、无管理员缓存的真实条件：清空 lru_cache、只 mock 传输层，
    确认后台同步仅以应用凭据出站，不触真实网关。
    """

    def setUp(self):
        super().setUp()
        # 关键：清空管理员缓存，确保缓存未命中、真的调用虚拟用户网关
        get_admin_username.cache_clear()
        self.addCleanup(get_admin_username.cache_clear)
        self.sent = []
        sent = self.sent

        def response(data):
            result = requests.Response()
            result.status_code = 200
            result._content = json.dumps({"result": True, "code": 0, "data": data}).encode()
            return result

        # patch 到 Session 类上后会绑定 session 实例，首参仅占位
        def fake_request(_session, method, url, **kwargs):
            sent.append({"url": url, "headers": kwargs.get("headers") or {}})
            if "virtual-users" in url:
                return response([{"bk_username": ADMIN_FROM_VIRTUAL_USER}])
            return response({"count": 0, "results": []})

        self.enterContext(mock.patch("api.utils.APIGW_URL_FORMAT", "https://{api_name}.invalid/{stage}"))
        # 无登录用户 + 后台进程（Celery 周期任务没有 Web request）
        self.enterContext(mock.patch("blueapps.utils.request_provider.get_local_request", return_value=None))
        self.enterContext(mock.patch("bk_resource.contrib.bk_api.is_backend", return_value=True))
        # 只 mock 传输层，不 mock get_admin_username / BatchLookupVirtualUserResource
        self.enterContext(mock.patch.object(requests.Session, "request", new=fake_request))

    def _assert_backend_app_identity(self, label):
        self.assertEqual(len(self.sent), 1, f"{label}: 只应有 IAM V4 一次出站，不依赖虚拟用户查询")
        iam = self.sent[0]

        self.assertEqual(iam["headers"]["X-Bk-Tenant-Id"], "tencent")
        iam_auth = json.loads(iam["headers"]["x-bkapi-authorization"])
        self.assertNotIn("bk_username", iam_auth, "后台应用身份不得携带任何用户账号")
        self.assertNotIn("bk_token", iam_auth)
        self.assertNotIn("access_token", iam_auth)

    def test_list_system_without_login_user_and_admin_cache(self):
        ListSystemResource().request({"page": 1, "page_size": 1})
        self._assert_backend_app_identity("系统列表")

    def test_retrieve_system_without_login_user_and_admin_cache(self):
        RetrieveSystemResource().request({"system_id": "test_system"})
        self._assert_backend_app_identity("系统详情")
