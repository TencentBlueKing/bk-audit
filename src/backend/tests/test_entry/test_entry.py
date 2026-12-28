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

from types import SimpleNamespace
from unittest import mock
from uuid import uuid1

from bkcrypto.contrib.django.ciphers import get_asymmetric_cipher
from django.test import RequestFactory, SimpleTestCase, override_settings

from apps.bk_crypto.crypto import FakeAsymmetricCipher, asymmetric_cipher
from apps.feature.handlers import FeatureHandler, get_entry_feature_toggle
from apps.feature.models import FeatureToggle
from services.web.entry.handler.entry import EntryHandler
from services.web.entry.resources import HomeResource
from tests.base import TestCase


@mock.patch("services.web.entry.handler.entry.get_entry_feature_toggle", new=dict)
class EntryHandlerTest(SimpleTestCase):
    @staticmethod
    def _build_request(username="admin"):
        request = RequestFactory().get("/")
        request.user = SimpleNamespace(username=username)
        return request

    @staticmethod
    def _get_global_meta_config(configs=None):
        configs = configs or {}

        def _get(config_key, *args, **kwargs):
            return configs.get(config_key, kwargs.get("default"))

        return _get

    @mock.patch("services.web.entry.handler.entry.resource.permission.check_permission")
    @mock.patch("services.web.entry.handler.entry.GlobalMetaConfig.get")
    def test_entry_returns_empty_platform_admin_users_by_default(self, mock_get, mock_check_permission):
        mock_check_permission.return_value = {}
        mock_get.side_effect = self._get_global_meta_config()

        data = EntryHandler.entry(self._build_request())

        self.assertEqual(data["platform_admin_users"], [])
        self.assertEqual(data["rum"], {"enabled": False})

    @mock.patch("services.web.entry.handler.entry.resource.permission.check_permission")
    @mock.patch("services.web.entry.handler.entry.GlobalMetaConfig.get")
    def test_entry_returns_platform_admin_users_from_global_meta_config(self, mock_get, mock_check_permission):
        mock_check_permission.return_value = {}
        mock_get.side_effect = self._get_global_meta_config({"platform_admin_users": ["admin", "operator"]})

        data = EntryHandler.entry(self._build_request())

        self.assertEqual(data["platform_admin_users"], ["admin", "operator"])

    @mock.patch("services.web.entry.handler.entry.resource.permission.check_permission")
    @mock.patch("services.web.entry.handler.entry.GlobalMetaConfig.get")
    def test_storage_menu_uses_only_list_storage_permission(self, mock_get, mock_check_permission):
        mock_get.side_effect = self._get_global_meta_config()
        for backend in ("v3", "v4"):
            for allowed in (True, False):
                with self.subTest(backend=backend, allowed=allowed), override_settings(IAM_PERMISSION_BACKEND=backend):
                    mock_check_permission.reset_mock()
                    mock_check_permission.return_value = {"list_storage": allowed}

                    data = EntryHandler.entry(self._build_request())

                    mock_check_permission.assert_called_once_with(action_ids="list_storage")
                    self.assertIs(data["super_manager"], allowed)

    @mock.patch("services.web.entry.handler.entry.resource.permission.check_permission", return_value={})
    @mock.patch("services.web.entry.handler.entry.GlobalMetaConfig.get")
    def test_home_resource_exposes_project_lazy_load_only_in_v4(self, mock_get, mock_permission):
        mock_get.side_effect = self._get_global_meta_config()
        for version, expected in (("v3", False), ("v4", True)):
            with self.subTest(version=version), override_settings(BKBASE_API_VERSION=version), mock.patch(
                "services.web.entry.resources.get_local_request", return_value=self._build_request()
            ):
                data = HomeResource().request()
                self.assertIs(data["feature_toggle"]["bkbase_project_rt_lazy_load"], expected)

    @mock.patch("services.web.entry.handler.entry.resource.permission.check_permission", return_value={})
    @mock.patch("services.web.entry.handler.entry.GlobalMetaConfig.get")
    def test_home_resource_exposes_display_name_mode_without_changing_username(self, mock_get, mock_permission):
        mock_get.side_effect = self._get_global_meta_config()
        for enabled, tenant_id, username in ((True, "tencent", "123456"), (False, "default", "operator")):
            with self.subTest(enabled=enabled), override_settings(
                BKPAAS_MULTI_TENANT_MODE=enabled,
                BK_TENANT_ID=tenant_id,
                BK_API_URL_TMPL="https://apigw.example.test/{api_name}",
            ), mock.patch.dict("os.environ", {"BKPAAS_ENVIRONMENT": "prod"}), mock.patch(
                "services.web.entry.resources.get_local_request", return_value=self._build_request(username)
            ):
                data = HomeResource().request()
                self.assertEqual(data["username"], username)
                self.assertEqual(
                    data["tenant_config"],
                    {
                        "BKPAAS_MULTI_TENANT_MODE": enabled,
                        "BK_TENANT_ID": tenant_id,
                        "BK_USER_WEB_APIGW_URL": "https://apigw.example.test/bk-user-web/prod",
                    },
                )


class EntryTest(TestCase):
    def test_default_crypto(self) -> None:
        """测试加密"""

        random_text: str = uuid1().hex
        encrypt_text: str = asymmetric_cipher.encrypt(random_text)
        decrypt_text: str = asymmetric_cipher.decrypt(encrypt_text)
        self.assertEquals(random_text, decrypt_text)
        self.assertTrue(asymmetric_cipher.verify(plaintext=random_text, signature=asymmetric_cipher.sign(random_text)))

    def test_fake_crypto(self) -> None:
        """
        测试虚拟加密
        """

        random_text: str = uuid1().hex
        encrypt_text: str = FakeAsymmetricCipher().encrypt(random_text)
        self.assertEquals(random_text, encrypt_text)

    def test_asymmetric_crypto(self) -> None:
        """测试非对称加密"""

        random_text: str = uuid1().hex
        cipher = get_asymmetric_cipher()
        encrypt_text: str = cipher.encrypt(random_text)
        decrypt_text: str = cipher.decrypt(encrypt_text)
        self.assertEquals(random_text, decrypt_text)
        self.assertTrue(cipher.verify(plaintext=random_text, signature=cipher.sign(random_text)))


class SystemDiagnosisFeatureTest(SimpleTestCase):
    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    @mock.patch("services.web.entry.handler.entry.resource.permission.check_permission", return_value={})
    @mock.patch("services.web.entry.handler.entry.GlobalMetaConfig.get")
    def test_diagnosis_entry_hides_document_when_disabled(self, mock_get, mock_permission):
        url = "https://docs.example.com/diagnosis"
        mock_get.side_effect = EntryHandlerTest._get_global_meta_config({"ieg_std_op_doc_url": url})
        for status, enabled in (("deny", False), ("available", True)):
            with self.subTest(status=status), override_settings(
                FEATURE_TOGGLE={"watermark": "deny", "ai_capability": "available", "system_diagnosis": status}
            ):
                data = EntryHandler.entry(EntryHandlerTest._build_request())
                self.assertIs(data["feature_toggle"]["system_diagnosis"], enabled)
                self.assertEqual(data["system_diagnosis"]["ieg_std_op_doc_url"], url if enabled else "")

    def test_only_explicit_multi_tenant_deny_hides_diagnosis(self):
        for multi_tenant, status, expected in (
            (True, "deny", False),
            (True, "available", True),
            (False, "deny", True),
            (False, "available", True),
        ):
            with self.subTest(multi_tenant=multi_tenant, status=status), override_settings(
                BKPAAS_MULTI_TENANT_MODE=multi_tenant,
                FEATURE_TOGGLE={"system_diagnosis": status},
            ):
                self.assertIs(FeatureHandler("system_diagnosis").check(), expected)


@override_settings(FEATURE_TOGGLE={"watermark": "deny", "ai_capability": "available", "system_diagnosis": "available"})
class AiCapabilityFeatureTest(TestCase):
    @override_settings(BKPAAS_MULTI_TENANT_MODE=True, ENVIRONMENT="stag")
    def test_multitenant_ai_requires_explicit_valid_deployment_status(self):
        FeatureToggle.objects.create(feature_id="ai_capability", status="available")
        for configured_status, expected in (
            (None, False),
            ("", False),
            ("false", False),
            ("deny", False),
            ("prod", False),
            ("available", True),
            ("stag", True),
        ):
            with self.subTest(configured_status=configured_status), override_settings(
                AI_CAPABILITY_FEATURE_OVERRIDE=configured_status
            ), self.assertNumQueries(0):
                self.assertIs(get_entry_feature_toggle()["ai_capability"], expected)
                self.assertIs(FeatureHandler("ai_capability").check(), expected)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=False, AI_CAPABILITY_FEATURE_OVERRIDE=None)
    def test_single_tenant_ai_keeps_default_and_database_precedence(self):
        self.assertIs(get_entry_feature_toggle()["ai_capability"], True)
        self.assertIs(FeatureHandler("ai_capability").check(), True)
        FeatureToggle.objects.create(feature_id="watermark", status="available")
        feature = FeatureToggle.objects.create(feature_id="ai_capability", status="deny")
        with self.assertNumQueries(1):
            self.assertEqual(
                get_entry_feature_toggle(), {"watermark": False, "ai_capability": False, "system_diagnosis": True}
            )
        self.assertIs(FeatureHandler("ai_capability").check(), False)
        feature.status = "available"
        feature.save()
        self.assertIs(get_entry_feature_toggle()["ai_capability"], True)
        self.assertIs(FeatureHandler("ai_capability").check(), True)

    @override_settings(
        BKPAAS_MULTI_TENANT_MODE=False,
        AI_CAPABILITY_FEATURE_OVERRIDE="deny",
        FEATURE_TOGGLE={"watermark": "deny", "ai_capability": "deny", "system_diagnosis": "available"},
    )
    def test_single_tenant_ai_respects_explicit_deny(self):
        self.assertIs(get_entry_feature_toggle()["ai_capability"], False)
        self.assertIs(FeatureHandler("ai_capability").check(), False)
        FeatureToggle.objects.create(feature_id="ai_capability", status="available")
        self.assertIs(get_entry_feature_toggle()["ai_capability"], True)
        self.assertIs(FeatureHandler("ai_capability").check(), True)
