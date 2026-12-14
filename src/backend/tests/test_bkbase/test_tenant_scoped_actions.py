"""单/多租户下三个通用读接口的 action 与最终 URL 契约。"""
import inspect
from unittest import mock

from django.test import SimpleTestCase, override_settings

from api.bk_base_v4.default import (
    BkBaseV4Resource,
    DataIdGet,
    DataIdTail,
    ResultTableResourceGet,
    _TenantScopedActionResource,
)

RESOURCES = (DataIdTail, DataIdGet, ResultTableResourceGet)
BASE_URL = "https://bkbase.example.test"
URL_DATA = {"namespace": "audit", "name": "data_a"}
PATHS = {
    DataIdTail: "/v4/namespaces/{namespace}/dataids/{name}/tail_kafka/",
    DataIdGet: "/v4/namespaces/{namespace}/dataids/{name}/",
    ResultTableResourceGet: "/v4/namespaces/{namespace}/resulttables/{name}/",
}


def tenant_action(cls, tenant="tenant_a"):
    return "/v4/tenants/{}/{}".format(tenant, PATHS[cls].removeprefix("/v4/"))


def build_full_url(resource_cls):
    with mock.patch.object(BkBaseV4Resource, "base_url", BASE_URL):
        return resource_cls().build_url(URL_DATA)


class TenantScopedActionContractTests(SimpleTestCase):
    def test_base_class_is_skipped_by_sdk_discovery(self):
        self.assertTrue(_TenantScopedActionResource.__name__.startswith("_"))

    def test_resources_are_concrete(self):
        for cls in RESOURCES:
            with self.subTest(resource=cls.__name__):
                self.assertFalse(inspect.isabstract(cls))

    def test_result_table_resource_get_keeps_data_id_get_contract(self):
        for attr in ("method", "url_keys", "RequestSerializer", "ResponseSerializer"):
            with self.subTest(attr=attr):
                self.assertEqual(getattr(ResultTableResourceGet, attr), getattr(DataIdGet, attr))

    def test_action_paths_start_with_v4(self):
        for cls in RESOURCES:
            with self.subTest(resource=cls.__name__):
                self.assertTrue(cls.action_path.startswith("/v4/"))


@override_settings(BKPAAS_MULTI_TENANT_MODE=False, BK_TENANT_ID="tenant_a", BKBASE_V4_TENANT="default")
class SingleTenantScopedActionTests(SimpleTestCase):
    def test_actions_keep_legacy_paths(self):
        for cls in RESOURCES:
            with self.subTest(resource=cls.__name__):
                self.assertEqual(cls().action, PATHS[cls])

    def test_full_urls_keep_legacy_paths(self):
        for cls in RESOURCES:
            with self.subTest(resource=cls.__name__):
                self.assertEqual(build_full_url(cls), BASE_URL + PATHS[cls].format(**URL_DATA))


@override_settings(BKPAAS_MULTI_TENANT_MODE=False, BK_TENANT_ID="tenant_a", BKBASE_V4_TENANT="custom_single")
class SingleTenantNonDefaultV4TenantTests(SimpleTestCase):
    """P2-1：单租户即使显式配置非 default 的 V4 租户，也保持旧路径。"""

    def test_actions_do_not_contain_tenants(self):
        for cls in RESOURCES:
            with self.subTest(resource=cls.__name__):
                action = cls().action
                self.assertEqual(action, PATHS[cls])
                self.assertNotIn("/tenants/", action)

    def test_full_urls_do_not_contain_tenants(self):
        for cls in RESOURCES:
            with self.subTest(resource=cls.__name__):
                url = build_full_url(cls)
                self.assertEqual(url, BASE_URL + PATHS[cls].format(**URL_DATA))
                self.assertNotIn("/tenants/", url)


@override_settings(BKPAAS_MULTI_TENANT_MODE=True, BK_TENANT_ID="tenant_a", BKBASE_V4_TENANT="tenant_a")
class MultiTenantScopedActionTests(SimpleTestCase):
    def test_actions_use_tenant_scoped_paths(self):
        for cls in RESOURCES:
            with self.subTest(resource=cls.__name__):
                self.assertEqual(cls().action, tenant_action(cls))

    def test_full_urls_use_tenant_scoped_paths(self):
        for cls in RESOURCES:
            with self.subTest(resource=cls.__name__):
                prefix = "/system" if cls is DataIdTail else ""
                self.assertEqual(build_full_url(cls), BASE_URL + prefix + tenant_action(cls).format(**URL_DATA))
                self.assertTrue(cls().use_admin_username)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True, BK_TENANT_ID="tenant a", BKBASE_V4_TENANT="tenant a")
    def test_tenant_is_quoted_before_replacement(self):
        self.assertEqual(
            DataIdGet().action,
            "/v4/tenants/tenant%20a/namespaces/{namespace}/dataids/{name}/",
        )
