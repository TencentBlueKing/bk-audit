"""验证个人权限与平台权限隔离，指定负责人不被冒充。"""
from copy import deepcopy
from types import SimpleNamespace
from unittest import mock

from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, SimpleTestCase, override_settings

from services.web.bkbase import permissions
from services.web.bkbase.common import get_bkbase_context
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.strategy_v2.utils import table
from services.web.strategy_v2.utils.table import MineBizRtTableHandler


@override_settings(BKBASE_API_VERSION="v4")
class PermissionTests(SimpleTestCase):
    def setUp(self):
        self.request = RequestFactory().get("/synthetic/")
        self.request.user = SimpleNamespace(bk_username="user_a", is_authenticated=True)
        self.request.COOKIES["bk_token"] = "synthetic"
        self.context = {
            "version": "v4",
            "user": "user_a",
            "request": self.request,
            "tenant": "tenant_a",
            "namespace": "audit",
        }
        self.enterContext(mock.patch("blueapps.utils.request_provider.get_local_request", return_value=self.request))
        self.enterContext(
            mock.patch.object(
                permissions.api.bk_base_v4.UserBkBaseV4Resource,
                "build_auth_args",
                return_value={"bk_token": "synthetic"},
            )
        )

    def test_platform_cannot_stand_for_personal_user(self):
        with self.assertRaises(PermissionDenied):
            permissions.check_user_rt({**self.context, "user": None}, rt_id="rt_a")

    def test_current_user_denial_not_replaced_by_platform(self):
        with mock.patch.object(permissions, "list_user_rts", return_value=[]):
            self.assertFalse(permissions.check_user_rt(self.context, rt_id="rt_denied"))

    def test_user_mine_filters_by_business(self):
        namespaces = [
            {
                "kind": "Namespace",
                "metadata": {"tenant": "tenant_a", "namespace": "bkbase", "name": "project_a"},
                "spec": {"name": "project_a"},
                "status": {"phase": "Ok"},
            }
        ]
        raw = {
            "pages_num": 1,
            "list": [
                {
                    "name": "7_table",
                    "alias": "Synthetic",
                    "type": "doris",
                    "permission_result": {"query": True},
                },
                {
                    "name": "8_other",
                    "alias": "Other",
                    "type": "doris",
                    "permission_result": {"query": True},
                },
            ],
        }
        with mock.patch.object(
            permissions.api.bk_base_v4, "user_namespaces_list", return_value=namespaces
        ), mock.patch.object(permissions.api.bk_base_v4, "user_dataset_list_raw", return_value=raw) as call:
            result = permissions.list_user_rts(self.context, bk_biz_id=7)
        self.assertEqual([r["result_table_id"] for r in result], ["7_table"])
        self.assertEqual(
            call.call_args.kwargs,
            {
                "tenant": "tenant_a",
                "namespace": "project_a",
                "page": 1,
                "page_size": table.RAW_PAGE_SIZE,
                "permissions": ["query"],
                "_request": self.context["request"],
            },
        )

    def test_full_raw_read_rejects_invalid_logical_id(self):
        namespaces = [
            {
                "kind": "Namespace",
                "metadata": {"tenant": "tenant_a", "namespace": "bkbase", "name": "project_a"},
                "spec": {"name": "project_a"},
                "status": {"phase": "Ok"},
            }
        ]
        raw = {
            "pages_num": 1,
            "list": [
                {
                    "name": "not-a-logical-id",
                    "alias": "Invalid",
                    "type": "doris",
                    "permission_result": {"query": True},
                }
            ],
        }
        with mock.patch.object(
            permissions.api.bk_base_v4, "user_namespaces_list", return_value=namespaces
        ), mock.patch.object(permissions.api.bk_base_v4, "user_dataset_list_raw", return_value=raw):
            with self.assertRaises(BKBaseResourceMappingError):
                permissions.list_user_rts(self.context)

    def test_other_owner_denial_is_returned_without_using_request_user(self):
        with mock.patch.object(permissions.api.bk_base_v4, "direct_auth_by_resources", return_value=[]):
            result = permissions.check_owner_result_tables(
                self.context,
                permissions=[{"user_id": "user_b", "object_id": "7_alpha", "action_id": "result_table.query_data"}],
            )
        self.assertEqual(result, [{"user_id": "user_b", "object_id": "7_alpha", "result": False}])

    def test_context_does_not_impersonate_user(self):
        with mock.patch("services.web.bkbase.common.get_local_request", return_value=None):
            with self.assertRaises(PermissionDenied):
                get_bkbase_context(user="user_a")

    def test_invalid_project_identity_fails_in_service_and_actual_menu_consumer(self):
        for rows in ([{"scope_id": "7"}], [{"kind": "Namespace", "metadata": {}, "spec": {}}]):
            with self.subTest(rows=rows), mock.patch.object(
                permissions.api.bk_base_v4, "user_namespaces_list", return_value=rows
            ), mock.patch.object(permissions, "get_bkbase_context", return_value=self.context), mock.patch(
                "services.web.bkbase.common.get_local_request", return_value=self.context["request"]
            ), mock.patch(
                "services.web.strategy_v2.utils.table.get_request_username", return_value="user_a"
            ):
                with self.assertRaises(BKBaseResourceMappingError):
                    permissions.list_user_bizs(self.context)
                with self.assertRaises(BKBaseResourceMappingError):
                    MineBizRtTableHandler("MineBizRt").list_tables()

    def test_v4_uses_projects_for_bulk_read_and_returns_tables(self):
        batches = [
            {
                "pages_num": 1,
                "list": [{"name": "7_alpha", "alias": "Synthetic", "permission_result": {"query": True}}],
            }
        ]
        for projects, expected in (
            ([], []),
            (["project_7"], [{"label": "Synthetic", "value": "7_alpha"}]),
        ):
            with self.subTest(projects=projects), mock.patch(
                "services.web.strategy_v2.utils.table.get_bkbase_context", return_value=self.context
            ), mock.patch(
                "services.web.strategy_v2.utils.table.get_request_username", return_value="user_a"
            ), mock.patch.object(
                permissions, "list_user_projects", return_value=projects
            ) as listing, mock.patch(
                "services.web.strategy_v2.utils.table.api.bk_base_v4.user_dataset_list_raw",
                return_value=deepcopy(batches[0]),
            ) as raw:
                self.assertEqual(MineBizRtTableHandler("MineBizRt", namespace="audit").list_tables(), expected)
            self.assertEqual(listing.call_args.kwargs, {"context": self.context})
            if not projects:
                raw.assert_not_called()
            else:
                self.assertEqual(
                    raw.call_args.kwargs,
                    {
                        "tenant": "tenant_a",
                        "namespace": "project_7",
                        "page": 1,
                        "page_size": table.RAW_PAGE_SIZE,
                        "permissions": ["query"],
                        "_request": self.context["request"],
                    },
                )

    def test_raw_dataset_rows_without_logical_id_do_not_raise_key_error(self):
        batches = [
            {
                "pages_num": 1,
                "list": [
                    {"alias": "No logical ID", "permission_result": {"query": True}},
                    {"name": "7_alpha", "alias": "Denied", "permission_result": {"query": False}},
                    {"name": "7_alpha", "alias": "Synthetic", "permission_result": {"query": True}},
                ],
            }
        ]
        with mock.patch(
            "services.web.strategy_v2.utils.table.get_bkbase_context", return_value=self.context
        ), mock.patch(
            "services.web.strategy_v2.utils.table.get_request_username", return_value="user_a"
        ), mock.patch.object(
            permissions, "list_user_projects", return_value=["project_7"]
        ), mock.patch(
            "services.web.strategy_v2.utils.table.api.bk_base_v4.user_dataset_list_raw",
            return_value=deepcopy(batches[0]),
        ):
            self.assertEqual(
                MineBizRtTableHandler("MineBizRt", namespace="audit").list_tables(),
                [{"label": "Synthetic", "value": "7_alpha"}],
            )
        with mock.patch(
            "services.web.strategy_v2.utils.table.get_bkbase_context", return_value=self.context
        ), mock.patch(
            "services.web.strategy_v2.utils.table.get_request_username", return_value="user_a"
        ), mock.patch.object(
            permissions, "list_user_projects", return_value=["project_7"]
        ), mock.patch(
            "services.web.strategy_v2.utils.table.api.bk_base_v4.user_dataset_list_raw",
            return_value={},
        ), self.assertRaises(
            BKBaseResourceMappingError
        ):
            MineBizRtTableHandler("MineBizRt", namespace="audit").list_tables()

    def test_raw_dataset_rows_use_name_and_alias(self):
        batches = [
            {
                "list": [
                    {
                        "name": "5016887_empty_risk",
                        "alias": "e——risk",
                        "type": "channel",
                        "permission_result": {"query": False},
                    },
                    {
                        "name": "5016887_empty_risk",
                        "alias": "e——risk",
                        "type": "doris",
                        "permission_result": {"query": True},
                    },
                    {"name": "xxxxxx", "alias": "exxxrisk", "type": "xxs", "permission_result": {"query": True}},
                ],
                "total": 3,
                "pages_num": 1,
            }
        ]
        with mock.patch(
            "services.web.strategy_v2.utils.table.get_bkbase_context", return_value=self.context
        ), mock.patch(
            "services.web.strategy_v2.utils.table.get_request_username", return_value="user_a"
        ), mock.patch.object(
            permissions, "list_user_projects", return_value=["project_7"]
        ), mock.patch(
            "services.web.strategy_v2.utils.table.api.bk_base_v4.user_dataset_list_raw",
            return_value=deepcopy(batches[0]),
        ), mock.patch.object(
            permissions, "list_user_rts", side_effect=AssertionError("paginated fallback called")
        ):
            # 保存链路只接受标准逻辑 RT ID，非标准 name 不进入候选。
            self.assertEqual(
                MineBizRtTableHandler("MineBizRt", namespace="audit").list_tables(),
                [
                    {"label": "e——risk", "value": "5016887_empty_risk"},
                ],
            )

    def test_raw_tables_reject_missing_and_empty_permission_results(self):
        """个人和平台都请求 query，权限结果缺失或为空时合法 RT 不得进入候选集。"""
        from services.web.strategy_v2.utils import table as table_utils

        def raw_row(**extra):
            return {"name": "7_alpha", "alias": "Synthetic", "type": "doris", **extra}

        for case, row in (
            ("permission_result_missing", raw_row()),
            ("permission_result_empty", raw_row(permission_result={})),
        ):
            with self.subTest(case=case):
                self.assertEqual(table_utils._raw_tables({"pages_num": 1, "list": [row]}), {})
        self.assertEqual(
            table_utils._raw_tables({"pages_num": 1, "list": [raw_row(permission_result={"query": True})]}),
            {"7_alpha": "Synthetic"},
        )

    def test_personal_raw_listing_rejects_missing_permission_result(self):
        """个人选表入口：permission_result 缺失且无备用 permissions 时返回空候选。"""
        raw = {"pages_num": 1, "list": [{"name": "7_alpha", "alias": "Synthetic", "type": "doris"}]}
        with mock.patch(
            "services.web.strategy_v2.utils.table.get_bkbase_context", return_value=self.context
        ), mock.patch(
            "services.web.strategy_v2.utils.table.get_request_username", return_value="user_a"
        ), mock.patch.object(
            permissions, "list_user_projects", return_value=["project_7"]
        ), mock.patch(
            "services.web.strategy_v2.utils.table.api.bk_base_v4.user_dataset_list_raw", return_value=deepcopy(raw)
        ):
            self.assertEqual(MineBizRtTableHandler("MineBizRt", namespace="audit").list_tables(), [])

    def test_platform_raw_listing_rejects_empty_permission_result(self):
        """平台选表入口：permission_result 为空且无备用 permissions 时返回空候选。"""
        raw = {
            "pages_num": 1,
            "list": [{"name": "7_alpha", "alias": "Synthetic", "type": "doris", "permission_result": {}}],
        }
        with mock.patch(
            "services.web.strategy_v2.utils.table.get_bkbase_context", return_value=self.context
        ), mock.patch(
            "services.web.strategy_v2.utils.table.api.bk_base_v4.dataset_list_raw", return_value=deepcopy(raw)
        ):
            self.assertEqual(table.list_platform_raw_tables(self.context, "project_7"), [])

    def test_bkbase_namespace_is_used_as_raw_path_parameter(self):
        batches = [
            {"pages_num": 1, "list": [{"name": "7_alpha", "alias": "Synthetic", "permission_result": {"query": True}}]}
        ]
        with mock.patch(
            "services.web.strategy_v2.utils.table.get_bkbase_context", return_value=self.context
        ), mock.patch(
            "services.web.strategy_v2.utils.table.get_request_username", return_value="user_a"
        ), mock.patch.object(
            permissions, "list_user_projects", return_value=["project_7"]
        ), mock.patch(
            "services.web.strategy_v2.utils.table.api.bk_base_v4.user_dataset_list_raw",
            return_value=deepcopy(batches[0]),
        ) as raw:
            self.assertEqual(
                MineBizRtTableHandler("MineBizRt", namespace="audit", bkbase_namespace="project_7").list_tables(),
                [{"label": "Synthetic", "value": "7_alpha"}],
            )
            self.assertEqual(
                raw.call_args.kwargs,
                {
                    "tenant": "tenant_a",
                    "namespace": "project_7",
                    "page": 1,
                    "page_size": table.RAW_PAGE_SIZE,
                    "permissions": ["query"],
                    "_request": self.context["request"],
                },
            )
        with mock.patch(
            "services.web.strategy_v2.utils.table.get_bkbase_context", return_value=self.context
        ), mock.patch(
            "services.web.strategy_v2.utils.table.get_request_username", return_value="user_a"
        ), mock.patch.object(
            permissions, "list_user_projects", return_value=["project_7"]
        ), self.assertRaises(
            PermissionDenied
        ):
            MineBizRtTableHandler("MineBizRt", namespace="audit", bkbase_namespace="other").list_tables()

    def test_menu_consumer_propagates_mapping_failure_instead_of_successful_empty_list(self):
        with mock.patch(
            "services.web.bkbase.common.get_local_request", return_value=self.context["request"]
        ), mock.patch(
            "services.web.strategy_v2.utils.table.get_request_username", return_value="user_a"
        ), mock.patch.object(
            permissions,
            "list_user_projects",
            side_effect=BKBaseResourceMappingError(message="Invalid Namespace identity"),
        ):
            with self.assertRaises(BKBaseResourceMappingError):
                MineBizRtTableHandler("MineBizRt").list_tables()

    def test_owner_permission_uses_same_application_check_when_owner_is_current_user(self):
        for owner in ("user_a", "user_b"):
            with self.subTest(owner=owner), mock.patch.object(
                permissions, "list_user_rts", return_value=[{"result_table_id": "rt_a"}]
            ) as personal, mock.patch.object(
                permissions.api.bk_base_v4,
                "direct_auth_by_resources",
                return_value=[{"resource_id": "7_alpha", "allowed": True}],
            ) as check, mock.patch.object(
                permissions.api.bk_base_v4,
                "result_table_info",
                return_value={
                    "kind": "ResultTable",
                    "metadata": {"tenant": "tenant_a", "namespace": "inputs", "name": "native_alpha"},
                    "spec": {"predefiendResultTableId": "7_alpha"},
                },
            ):
                self.assertEqual(
                    permissions.check_owner_result_tables(
                        self.context,
                        permissions=[
                            {"user_id": owner, "object_id": "7_alpha", "action_id": "result_table.query_data"}
                        ],
                    ),
                    [{"user_id": owner, "object_id": "7_alpha", "result": True}],
                )
                self.assertEqual(check.call_args.kwargs["user_id"], owner)
                personal.assert_not_called()

    def test_batch_owner_permission_never_reuses_current_user_table_list(self):
        for owner in ("user_a", "user_b"):
            with self.subTest(owner=owner), mock.patch.object(
                permissions, "get_bkbase_context", return_value=self.context
            ), mock.patch.object(
                permissions, "list_user_rts", return_value=[{"result_table_id": "rt_a"}]
            ) as personal, mock.patch.object(
                permissions.api.bk_base_v4, "direct_auth_by_resources", return_value=[]
            ):
                self.assertEqual(
                    permissions.user_auth_batch_check(
                        permissions=[{"user_id": owner, "object_id": "7_alpha", "action_id": "result_table.query_data"}]
                    ),
                    [{"user_id": owner, "object_id": "7_alpha", "result": False}],
                )
                personal.assert_not_called()

    def test_parse_namespace_rows_skips_malformed_metadata_and_non_bkbase_scope(self):
        from services.web.bkbase.common import parse_namespace_rows

        rows = [
            {"kind": "Namespace", "metadata": ["not", "a", "dict"], "spec": {}},
            {
                "kind": "Namespace",
                "metadata": {"tenant": "tenant_a", "namespace": "other", "name": "wrong_scope"},
                "spec": {},
            },
            {
                "kind": "Namespace",
                "metadata": {"tenant": "tenant_a", "namespace": "bkbase", "name": "valid_proj"},
                "spec": {},
                "status": None,
            },
        ]
        self.assertEqual(parse_namespace_rows(rows, "tenant_a"), {"valid_proj": "valid_proj"})
