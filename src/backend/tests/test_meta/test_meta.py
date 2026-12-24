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

from django.conf import settings
from rest_framework.test import APIRequestFactory

from apps.meta.constants import SystemAuditStatusEnum
from apps.meta.exceptions import ActionHasExist, BKAppNotExists, SystemHasExist
from apps.meta.handlers.system_diagnosis import SystemDiagnosisPushHandler
from apps.meta.models import (
    Action,
    CustomField,
    Field,
    ResourceType,
    System,
    SystemFavorite,
    SystemRole,
)
from apps.meta.serializers import SystemListRequestSerializer
from apps.meta.views.system_views import SystemsViewSet
from apps.permission.handlers.actions import ActionEnum
from core.testing import assert_dict_contains, assert_list_contains
from core.utils.data import ordered_dict_to_json, trans_object_local
from services.web.common.constants import ScopeType
from services.web.databus.models import Snapshot
from services.web.scene.models import Scene, SceneSystem
from tests.base import TestCase
from tests.test_meta.constants import (
    BIZS_LIST_API_RESP,
    BKLOG_PERMISSION_VERSION_API_RESP,
    BULK_SYSTEM_COLLECTORS_STATUS_API_RESP,
    CUSTOM_FIELD_DATA,
    FIELDS_DATA,
    GET_APP_INFO_DATA,
    GET_APP_INFO_PARAMS,
    GET_AUTH_SYSTEMS_API_RESP,
    GET_CUSTOM_FIELDS_DATA,
    GET_CUSTOM_FIELDS_EXCEPT_PARAMS,
    GET_CUSTOM_FIELDS_PARAMS,
    GET_GLOBAL_META_CONFIG_INFO_DATA,
    GET_GLOBAL_META_CONFIG_INFO_PARAMS,
    GET_GLOBALS_API_RESP,
    GET_GLOBALS_DATA,
    GET_SPACES_MINE_API_RESP,
    GET_SPACES_MINE_DATA,
    GET_SPACES_MINE_OF_V2_DATA,
    GET_STANDARD_FIELDS_DATA,
    GET_STANDARD_FIELDS_PARAMS,
    GLOBAL_CHOICES,
    LIST_USERS_API_RESP,
    LIST_USERS_DATA,
    LIST_USERS_PARAMS,
    RESOURCE_TYPE_DATA,
    RESOURCE_TYPE_LIST_DATA,
    RESOURCE_TYPE_LIST_DATA2,
    RESOURCE_TYPE_LIST_PARAMS,
    RESOURCE_TYPE_SCHEMA_PARAMS,
    RESOURCE_TYPE_SON_DATA,
    RESOURCE_TYPE_SON_SON2_DATA,
    RESOURCE_TYPE_SON_SON_DATA,
    RESOURCE_TYPE_TREE_DATA,
    RETRIEVE_USER_API_RESP,
    RETRIEVE_USER_DATA,
    RETRIEVE_USER_PARAMS,
    SET_GLOBAL_META_CONFIG_DATA,
    SET_GLOBAL_META_CONFIG_PARAMS,
    SNAPSHOT_DATA,
    SYSTEM_BULK_DATA,
    SYSTEM_DATA2,
    SYSTEM_FILTER_DATA,
    SYSTEM_FILTER_OF_NOT_SYSTEM_IDS_PARAMS,
    SYSTEM_FILTER_PARAMS,
    SYSTEM_INFO_DATA,
    SYSTEM_INFO_PARAMS,
    SYSTEM_LIST_ALL_DATA,
    SYSTEM_LIST_ALL_OF_ACTION_IDS_DATA,
    SYSTEM_LIST_ALL_OF_ACTION_IDS_PARAMS,
    SYSTEM_LIST_ALL_PARAMS,
    SYSTEM_LIST_DATA,
    SYSTEM_LIST_OF_NOT_SORT_DATA,
    SYSTEM_LIST_OF_NOT_SORT_PARAMS,
    SYSTEM_LIST_OF_NOT_SYSTEMS_PARAMS,
    SYSTEM_LIST_OF_SORT_EQ_DATA,
    SYSTEM_LIST_OF_SORT_EQ_PARAMS,
    SYSTEM_LIST_OF_SORT_GT_DATA,
    SYSTEM_LIST_OF_SORT_GT_PARAMS,
    SYSTEM_LIST_PARAMS,
    SYSTEM_OF_SCHEMA_DATA,
    SYSTEM_ROLE_DATA,
    UNI_APPS_QUERY_API_RESP,
    UPDATE_CUSTOM_FIELDS_PARAMS,
    PermissionMock,
)


def mock_system_permissions(systems, *args, **kwargs):
    permission_map = {
        f"{settings.BK_IAM_SYSTEM_ID}test": {"view_system": True, "edit_system": False},
        settings.BK_IAM_SYSTEM_ID: {"view_system": False, "edit_system": True},
    }
    for system in systems:
        system["permission"] = permission_map.get(system["system_id"], {"view_system": False, "edit_system": False})
    return systems


class MetaTest(TestCase):
    def setUp(self) -> None:
        System.objects.bulk_create(SYSTEM_BULK_DATA)
        SystemRole.objects.create(**SYSTEM_ROLE_DATA)
        ResourceType.objects.create(**RESOURCE_TYPE_DATA)
        self.snapshot = Snapshot.objects.create(**SNAPSHOT_DATA)
        Field.objects.create(**FIELDS_DATA)
        CustomField.objects.create(**CUSTOM_FIELD_DATA)
        self.patcher_1 = mock.patch("meta.resources.default_cache.set", mock.Mock(return_value=None))
        self.patcher_2 = mock.patch("meta.resources.default_cache.get", mock.Mock(return_value=None))
        self.patcher_1.start()
        self.patcher_2.start()

    def tearDown(self):
        self.patcher_1.stop()
        self.patcher_2.stop()

    @mock.patch(
        "meta.resources.resource.databus.collector.bulk_system_collectors_status",
        mock.Mock(return_value=BULK_SYSTEM_COLLECTORS_STATUS_API_RESP),
    )
    @mock.patch("meta.resources.wrapper_permission_field", PermissionMock.wrapper_permission_field)
    def test_system_list(self):
        """SystemListResource"""
        result_of_ordered = self.resource.meta.system_list(**SYSTEM_LIST_PARAMS)
        result_of_json = ordered_dict_to_json(result_of_ordered)
        result = [item for item in result_of_json if item.pop("id", None)]
        assert_list_contains(result, SYSTEM_LIST_DATA)

    @mock.patch("meta.resources.wrapper_permission_field", PermissionMock.wrapper_permission_field)
    def test_system_list_of_not_systems(self):
        """SystemListResource"""
        result = self.resource.meta.system_list(**SYSTEM_LIST_OF_NOT_SYSTEMS_PARAMS)
        self.assertEqual(result, [])

    def test_system_list_filter_actions_serializer_validates_known_actions(self):
        """SystemListResource filter_actions serializer"""
        serializer = SystemListRequestSerializer(
            data={"namespace": "default", "filter_actions": "view_system,edit_system"}
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["filter_actions"], ["view_system", "edit_system"])

    def test_system_list_filter_actions_serializer_treats_null_as_no_filter(self):
        """SystemListResource filter_actions null means no permission filter"""
        serializer = SystemListRequestSerializer(data={"namespace": "default", "filter_actions": None})

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["filter_actions"], [])

    def test_system_list_filter_actions_serializer_rejects_unknown_actions(self):
        """SystemListResource filter_actions serializer"""
        serializer = SystemListRequestSerializer(data={"namespace": "default", "filter_actions": "delete_system"})

        self.assertFalse(serializer.is_valid())
        self.assertIn("filter_actions", serializer.errors)

    @mock.patch(
        "meta.resources.resource.databus.collector.bulk_system_collectors_status",
        mock.Mock(return_value=BULK_SYSTEM_COLLECTORS_STATUS_API_RESP),
    )
    @mock.patch("meta.resources.wrapper_permission_field", mock_system_permissions)
    def test_system_list_filter_actions_by_view_system(self):
        """SystemListResource filter_actions"""
        result = self.resource.meta.system_list(namespace="default", filter_actions="view_system")

        self.assertEqual([system["system_id"] for system in result], [f"{settings.BK_IAM_SYSTEM_ID}test"])

    @mock.patch(
        "meta.resources.resource.databus.collector.bulk_system_collectors_status",
        mock.Mock(return_value=BULK_SYSTEM_COLLECTORS_STATUS_API_RESP),
    )
    @mock.patch("meta.resources.wrapper_permission_field", mock_system_permissions)
    def test_system_list_filter_actions_uses_any_action(self):
        """SystemListResource filter_actions"""
        result = self.resource.meta.system_list(namespace="default", filter_actions="view_system,edit_system")

        self.assertEqual(
            {system["system_id"] for system in result},
            {f"{settings.BK_IAM_SYSTEM_ID}test", settings.BK_IAM_SYSTEM_ID},
        )

    @mock.patch("apps.permission.handlers.drf.IAMPermission.has_permission", mock.Mock(return_value=True))
    @mock.patch("meta.resources.get_request_username", mock.Mock(return_value="admin"))
    @mock.patch(
        "meta.resources.resource.databus.collector.bulk_system_collectors_status",
        mock.Mock(return_value=BULK_SYSTEM_COLLECTORS_STATUS_API_RESP),
    )
    @mock.patch("meta.resources.wrapper_permission_field", mock_system_permissions)
    def test_system_list_filter_actions_before_view_pagination(self):
        """SystemListResource filter_actions pagination"""
        request = APIRequestFactory().get(
            "/api/v1/meta/namespaces/default/systems/",
            {"filter_actions": "view_system", "page": 1, "page_size": 1},
        )
        request.user = SimpleNamespace(username="admin", is_authenticated=True, is_active=True)
        view = SystemsViewSet.as_view({"get": "list"})

        response = view(request, namespace="default")

        self.assertEqual(response.data["total"], 1)
        self.assertEqual(len(response.data["results"]), 1)
        self.assertEqual(response.data["results"][0]["system_id"], f"{settings.BK_IAM_SYSTEM_ID}test")

    @mock.patch(
        "meta.resources.resource.databus.collector.bulk_system_collectors_status",
        mock.Mock(return_value=BULK_SYSTEM_COLLECTORS_STATUS_API_RESP),
    )
    @mock.patch("meta.resources.wrapper_permission_field", PermissionMock.wrapper_permission_field)
    def test_system_list_of_not_sort(self):
        """SystemListResource"""
        result_of_ordered = self.resource.meta.system_list(**SYSTEM_LIST_OF_NOT_SORT_PARAMS)
        result_of_json = ordered_dict_to_json(result_of_ordered)
        result = [item for item in result_of_json if item.pop("id", None)]
        assert_list_contains(result, SYSTEM_LIST_OF_NOT_SORT_DATA)

    @mock.patch(
        "meta.resources.resource.databus.collector.bulk_system_collectors_status",
        mock.Mock(return_value=BULK_SYSTEM_COLLECTORS_STATUS_API_RESP),
    )
    @mock.patch("meta.resources.wrapper_permission_field", PermissionMock.wrapper_permission_field)
    def test_system_list_of_sort_eq(self):
        """SystemListResource"""
        result = self.resource.meta.system_list(**SYSTEM_LIST_OF_SORT_EQ_PARAMS)
        result_of_json = ordered_dict_to_json(result)
        result = [item for item in result_of_json if item.pop("id", None)]
        assert_list_contains(result, SYSTEM_LIST_OF_SORT_EQ_DATA)

    @mock.patch(
        "meta.resources.resource.databus.collector.bulk_system_collectors_status",
        mock.Mock(return_value=BULK_SYSTEM_COLLECTORS_STATUS_API_RESP),
    )
    @mock.patch("meta.resources.wrapper_permission_field", PermissionMock.wrapper_permission_field)
    def test_system_list_of_sort_gt(self):
        """SystemListResource"""
        result = self.resource.meta.system_list(**SYSTEM_LIST_OF_SORT_GT_PARAMS)
        result_of_json = ordered_dict_to_json(result)
        result = [item for item in result_of_json if item.pop("id", None)]
        assert_list_contains(result, SYSTEM_LIST_OF_SORT_GT_DATA)

    @mock.patch("meta.resources.wrapper_permission_field", PermissionMock.wrapper_permission_field)
    def test_system_list_all(self):
        """SystemListAllResource"""
        result = self.resource.meta.system_list_all(**SYSTEM_LIST_ALL_PARAMS)
        self.assertEqual(result, SYSTEM_LIST_ALL_DATA)

    @mock.patch("meta.resources.ScopePermission.get_system_ids_for_scope")
    @mock.patch("meta.resources.wrapper_permission_field", PermissionMock.wrapper_permission_field)
    def test_system_list_all_filter_by_scope(self, mock_get_system_ids_for_scope):
        """SystemListAllResource 传 scope 时按 scope 可见系统过滤"""
        mock_get_system_ids_for_scope.return_value = [settings.BK_IAM_SYSTEM_ID]

        result = self.resource.meta.system_list_all(
            **{
                **SYSTEM_LIST_ALL_OF_ACTION_IDS_PARAMS,
                "scope_type": ScopeType.CROSS_SYSTEM,
            }
        )

        self.assertEqual([system["system_id"] for system in result], [settings.BK_IAM_SYSTEM_ID])
        mock_get_system_ids_for_scope.assert_called_once()

    @mock.patch("meta.resources.wrapper_permission_field", PermissionMock.wrapper_permission_field)
    def test_system_list_all_of_not_action_ids(self):
        """SystemListAllResource"""
        System.objects.filter().delete()
        System.objects.create(**SYSTEM_DATA2)
        result = self.resource.meta.system_list_all(**SYSTEM_LIST_ALL_OF_ACTION_IDS_PARAMS)
        self.assertEqual(result, SYSTEM_LIST_ALL_OF_ACTION_IDS_DATA)

    def test_system_info(self):
        """SystemInfoResource"""
        result = self.resource.meta.system_info(**SYSTEM_INFO_PARAMS)
        result.pop("id", None)
        result["provider_config"].pop("token", None)
        assert_dict_contains(result, SYSTEM_INFO_DATA)

    def test_resource_type_list(self):
        """ResourceTypeListResource"""
        result = self.resource.meta.resource_type_list(**RESOURCE_TYPE_LIST_PARAMS)
        result = ordered_dict_to_json(result)
        resource_type_ids = ",".join([resource_type["resource_type_id"] for resource_type in result])
        snapshot_status_dict = self.resource.databus.collector.snapshot_status(
            system_id=self.snapshot.system_id, resource_type_ids=resource_type_ids
        )
        for resource_type in result:
            resource_type.update(snapshot_status_dict[resource_type["resource_type_id"]])
        self.assertEqual(result, [RESOURCE_TYPE_LIST_DATA])

    def test_resource_type_list_of_not_item(self):
        """ResourceTypeListResource"""
        Snapshot.objects.filter(system_id=self.snapshot.system_id).delete()
        result = self.resource.meta.resource_type_list(**RESOURCE_TYPE_LIST_PARAMS)
        result = ordered_dict_to_json(result)
        resource_type_ids = ",".join([resource_type["resource_type_id"] for resource_type in result])
        snapshot_status_list = self.resource.databus.collector.snapshot_status(
            system_id=self.snapshot.system_id, resource_type_ids=resource_type_ids
        )
        for resource_type in result:
            resource_type.update(snapshot_status_list[resource_type["resource_type_id"]])
        self.assertEqual(result, [RESOURCE_TYPE_LIST_DATA2])

    @mock.patch(
        "meta.resources.SearchLogPermission.get_auth_systems", mock.Mock(return_value=GET_AUTH_SYSTEMS_API_RESP)
    )
    def test_system_filter(self):
        """SystemFilter"""
        result = self.resource.meta.resource_type_search_list(**SYSTEM_FILTER_PARAMS)
        self.assertEqual(result, SYSTEM_FILTER_DATA)

    @mock.patch(
        "meta.resources.SearchLogPermission.get_auth_systems", mock.Mock(return_value=GET_AUTH_SYSTEMS_API_RESP)
    )
    def test_system_filter_of_not_system_ids(self):
        """SystemFilter"""
        result = self.resource.meta.resource_type_search_list(**SYSTEM_FILTER_OF_NOT_SYSTEM_IDS_PARAMS)
        self.assertEqual(result, SYSTEM_FILTER_DATA)

    @mock.patch("meta.utils.globals.api.bk_log.get_globals", mock.Mock(return_value=GET_GLOBALS_API_RESP))
    def test_get_globals(self):
        """GetGlobalsResource"""
        result = self.resource.meta.get_globals()
        storage_duration_time_of_json = ordered_dict_to_json(result["storage_duration_time"])
        storage_duration_timeof_id = trans_object_local([item for item in storage_duration_time_of_json], ["id"])
        result.update({"storage_duration_time": storage_duration_timeof_id})
        self.assertEqual(result, GET_GLOBALS_DATA)

    def test_get_standard_fields(self):
        """GetStandardFieldsResource"""
        result = self.resource.meta.get_standard_fields(**GET_STANDARD_FIELDS_PARAMS)
        self.assertEqual(result, GET_STANDARD_FIELDS_DATA)

    def test_get_custom_fields(self):
        """GetCustomFieldsResource"""
        result = self.resource.meta.get_custom_fields(**GET_CUSTOM_FIELDS_PARAMS)
        self.assertEqual(result, GET_CUSTOM_FIELDS_DATA)

    def test_get_custom_fields_of_except(self):
        """GetCustomFieldsResource"""
        result = self.resource.meta.get_custom_fields(**GET_CUSTOM_FIELDS_EXCEPT_PARAMS)
        self.assertEqual(result, None)

    def test_update_custom_fields(self):
        """UpdateCustomFieldsResource"""
        result = self.resource.meta.update_custom_fields(**UPDATE_CUSTOM_FIELDS_PARAMS)
        self.assertEqual(result, None)

    @mock.patch("meta.resources.api.bk_paas.uni_apps_query", mock.Mock(return_value=UNI_APPS_QUERY_API_RESP))
    @mock.patch("meta.resources.SearchLogPermission.any_search_log_permission", mock.Mock(return_value=None))
    def test_get_app_info(self):
        """GetAppInfoResource"""
        self.resource.meta.get_app_info(**GET_APP_INFO_PARAMS)
        result = self.resource.meta.get_app_info(**GET_APP_INFO_PARAMS)
        result = ordered_dict_to_json(result)
        self.assertEqual(result, GET_APP_INFO_DATA)

    @mock.patch("meta.resources.api.bk_paas.uni_apps_query", mock.Mock(return_value=[]))
    @mock.patch("meta.resources.SearchLogPermission.any_search_log_permission", mock.Mock(return_value=None))
    def test_get_app_info_of_not_resp(self):
        """GetAppInfoResource"""
        with self.assertRaises(BKAppNotExists):
            self.resource.meta.get_app_info(**GET_APP_INFO_PARAMS)

    def test_resource_type_schema(self):
        """ResourceTypeSchema"""
        System.objects.filter().delete()
        System.objects.create(**SYSTEM_OF_SCHEMA_DATA)
        self.resource.meta.resource_type_schema(**RESOURCE_TYPE_SCHEMA_PARAMS)
        result = self.resource.meta.resource_type_schema(**RESOURCE_TYPE_SCHEMA_PARAMS)
        self.assertEqual(result, [])

    def test_set_global_meta_config(self):
        """SetGlobalMetaConfigResource"""
        result = self.resource.meta.set_global_meta_config(**SET_GLOBAL_META_CONFIG_PARAMS)
        self.assertEqual(result, SET_GLOBAL_META_CONFIG_DATA)

    def test_get_global_meta_config_info(self):
        """GetGlobalMetaConfigInfoResource"""
        self.test_set_global_meta_config()
        result = self.resource.meta.get_global_meta_config_info(**GET_GLOBAL_META_CONFIG_INFO_PARAMS)
        self.assertEqual(result, GET_GLOBAL_META_CONFIG_INFO_DATA)

    @mock.patch("meta.resources.api.bk_log.bizs_list", mock.Mock(return_value=BIZS_LIST_API_RESP))
    @mock.patch(
        "meta.resources.settings.BKLOG_PERMISSION_VERSION",
        mock.Mock(return_value=BKLOG_PERMISSION_VERSION_API_RESP),
    )
    def test_get_spaces_mine(self):
        """GetSpacesMineResource"""
        result = self.resource.meta.get_spaces_mine()
        result = ordered_dict_to_json(result)
        self.assertEqual(result, GET_SPACES_MINE_DATA)

    @mock.patch("meta.resources.settings.BKLOG_PERMISSION_VERSION", "2")
    @mock.patch("meta.resources.api.bk_log.get_spaces_mine", mock.Mock(return_value=GET_SPACES_MINE_API_RESP))
    def test_get_spaces_mine_of_v2(self):
        """GetSpacesMineResource"""
        result = self.resource.meta.get_spaces_mine()
        result = ordered_dict_to_json(result)
        self.assertEqual(result, GET_SPACES_MINE_OF_V2_DATA)

    @mock.patch("meta.resources.settings.BKLOG_PERMISSION_VERSION", "2")
    @mock.patch("meta.resources.api.bk_log.get_spaces_mine", return_value=[])
    def test_get_spaces_mine_permission_filter(self, get_spaces_mine):
        for params, expected in [
            ({}, {}),
            ({"has_permission": "true"}, {"has_permission": True}),
            ({"has_permission": "false"}, {"has_permission": False}),
        ]:
            with self.subTest(params=params):
                self.assertEqual(self.resource.meta.get_spaces_mine.request(params), [])
                get_spaces_mine.assert_called_once_with(**expected)
                get_spaces_mine.reset_mock()

    @mock.patch("meta.resources.api.user_manage.list_users", mock.Mock(return_value=LIST_USERS_API_RESP))
    def test_list_users(self):
        """ListUsersResource"""
        result = self.resource.meta.list_users(**LIST_USERS_PARAMS)
        self.assertEqual(result, LIST_USERS_DATA)

    @mock.patch("meta.resources.api.user_manage.retrieve_user", mock.Mock(return_value=RETRIEVE_USER_API_RESP))
    def test_retrieve_user(self):
        """RetrieveUserResource"""
        self.resource.meta.retrieve_user(**RETRIEVE_USER_PARAMS)
        result = self.resource.meta.retrieve_user(**RETRIEVE_USER_PARAMS)
        self.assertEqual(result, RETRIEVE_USER_DATA)

    def test_get_global_choices(self):
        """GetGlobalChoicesResource"""
        self.maxDiff = None
        result = self.resource.meta.get_global_choices()
        for key, expected in GLOBAL_CHOICES.items():
            self.assertIn(key, result)
            self.assertEqual(result[key], expected)

    def test_manage_resource_type(self):
        """CreateResourceTypeResource"""
        root_unique_id = RESOURCE_TYPE_DATA["system_id"] + ":" + RESOURCE_TYPE_DATA["resource_type_id"]
        self.resource.meta.create_resource_type(**RESOURCE_TYPE_SON_DATA)
        created_2 = self.resource.meta.create_resource_type(**RESOURCE_TYPE_SON_SON_DATA)
        created_3 = self.resource.meta.create_resource_type(**RESOURCE_TYPE_SON_SON2_DATA)
        _ = self.resource.meta.list_resource_type(system_id=RESOURCE_TYPE_DATA['system_id'])
        result = self.resource.meta.get_resource_type_tree(system_id=RESOURCE_TYPE_DATA['system_id'])
        self.assertEqual(result, RESOURCE_TYPE_TREE_DATA)
        result = self.resource.meta.get_resource_type(unique_id=created_3["unique_id"])
        self.assertEqual(
            result["ancestors"], [RESOURCE_TYPE_SON_DATA["resource_type_id"], RESOURCE_TYPE_DATA["resource_type_id"]]
        )
        result = self.resource.meta.get_resource_type(unique_id=created_2["unique_id"])
        self.assertEqual(
            result["ancestors"], [RESOURCE_TYPE_SON_DATA["resource_type_id"], RESOURCE_TYPE_DATA["resource_type_id"]]
        )
        self.resource.meta.delete_resource_type(unique_id=root_unique_id)
        result = self.resource.meta.get_resource_type(unique_id=created_3["unique_id"])
        self.assertEqual(result["ancestors"], [RESOURCE_TYPE_SON_DATA["resource_type_id"]])


class TestScopedLogSearchOptions(TestCase):
    def setUp(self):
        self.first_scene = Scene.objects.create(name="First search scope")
        self.second_scene = Scene.objects.create(name="Second search scope")
        for system_id, scene, namespace, status in [
            ("first", self.first_scene, self.namespace, SystemAuditStatusEnum.ACCESSED),
            ("second", self.first_scene, self.namespace, SystemAuditStatusEnum.ACCESSED),
            ("third", self.second_scene, self.namespace, SystemAuditStatusEnum.ACCESSED),
            ("pending", self.first_scene, self.namespace, SystemAuditStatusEnum.PENDING),
            ("other-namespace", self.first_scene, "other-namespace", SystemAuditStatusEnum.ACCESSED),
        ]:
            System.objects.create(system_id=system_id, instance_id=system_id, namespace=namespace, audit_status=status)
            SceneSystem.objects.create(scene=scene, system_id=system_id)
            Action.objects.create(
                system_id=system_id, action_id=system_id, name=system_id, unique_id=f"{system_id}:action"
            )
            ResourceType.objects.create(
                system_id=system_id, resource_type_id=system_id, name=system_id, unique_id=f"{system_id}:{system_id}"
            )

    @mock.patch("services.web.common.scope_permission.Permission")
    def test_options_follow_scene_and_selected_system(self, permission_cls):
        permission_cls.return_value.get_authorized_resource_ids.side_effect = (
            lambda action, resource_type: [str(self.first_scene.pk), str(self.second_scene.pk)]
            if action == ActionEnum.VIEW_SCENE
            else []
        )
        permission_cls.return_value.is_allowed.side_effect = (
            lambda action, resources, **kwargs: action == ActionEnum.VIEW_SCENE
        )

        for lookup in (self.resource.meta.action_search_list, self.resource.meta.resource_type_search_list):
            for scene, system_ids, expected_ids in [
                (self.first_scene, "", ["first", "second"]),
                (self.first_scene, "second", ["second"]),
                (self.first_scene, "second,third", ["second"]),
                (self.first_scene, "third", []),
                (self.second_scene, "", ["third"]),
            ]:
                with self.subTest(lookup=lookup, scene=scene.pk, system_ids=system_ids):
                    options = lookup.request(
                        namespace=self.namespace, scope_type=ScopeType.SCENE, scope_id=scene.pk, system_ids=system_ids
                    )
                    self.assertEqual(options, [{"id": item, "name": f"{item} ({item})"} for item in expected_ids])

    @mock.patch("services.web.common.scope_permission.Permission")
    def test_denied_scene_does_not_fall_back_to_other_authorized_systems(self, permission_cls):
        permission_cls.return_value.get_authorized_resource_ids.side_effect = (
            lambda action, resource_type: [str(self.second_scene.pk)] if action == ActionEnum.VIEW_SCENE else []
        )
        permission_cls.return_value.is_allowed.return_value = False

        for lookup in (self.resource.meta.action_search_list, self.resource.meta.resource_type_search_list):
            with self.subTest(lookup=lookup):
                self.assertEqual(
                    lookup.request(namespace=self.namespace, scope_type=ScopeType.SCENE, scope_id=self.first_scene.pk),
                    [],
                )
                self.assertEqual(lookup.request(namespace=self.namespace), [{"id": "third", "name": "third (third)"}])


class TestChangeSystemDiagnosisPushResource(TestCase):
    @mock.patch.object(SystemDiagnosisPushHandler, "change_push_status", return_value=True)
    def test_change_push_enable_success(self, mock_change_push_status):
        """
        测试启用系统诊断推送时，接口返回成功（True）。
        """
        system = System.objects.create(**SYSTEM_DATA2)
        validated_request_data = {"system_id": system.system_id, "enable": True}
        response = self.resource.meta.change_system_diagnosis_push(validated_request_data)
        self.assertEqual(response, {"success": True})
        # 验证调用时传入的参数
        mock_change_push_status.assert_called_once_with(enable_push=True)

    @mock.patch.object(SystemDiagnosisPushHandler, "change_push_status", return_value=True)
    def test_change_push_disable_success(self, mock_change_push_status):
        """
        测试禁用系统诊断推送时，接口返回成功（True）。
        """
        system = System.objects.create(**SYSTEM_DATA2)
        validated_request_data = {"system_id": system.system_id, "enable": False}
        response = self.resource.meta.change_system_diagnosis_push(validated_request_data)
        self.assertEqual(response, {"success": True})
        mock_change_push_status.assert_called_once_with(enable_push=False)


class TestDeleteSystemDiagnosisPushResource(TestCase):
    @mock.patch.object(SystemDiagnosisPushHandler, "delete_push")
    def test_delete_push(self, mock_delete_push):
        """
        测试删除系统诊断推送时，delete_push 方法被正确调用。
        该接口不返回数据，默认返回 None。
        """
        system = System.objects.create(**SYSTEM_DATA2)
        validated_request_data = {"system_id": system.system_id}
        result = self.resource.meta.delete_system_diagnosis_push(validated_request_data)
        self.assertIsNone(result)
        mock_delete_push.assert_called_once_with()


class TestCreateSystem(TestCase):
    @mock.patch("apps.meta.resources.System.gen_auth_token", return_value="test_token")
    @mock.patch("meta.resources.wrapper_permission_field", PermissionMock.wrapper_permission_field)
    def test_create_system_success(self, mock_gen_token):
        """Test creating a new system successfully."""
        validated_request_data = {
            "source_type": "bk_audit",
            "instance_id": "test_system",
            "namespace": "default",
            "name": "Test System",
            "name_en": "Test System",
            "clients": ["app_code1"],
            "description": "Test description",
            "callback_url": "https://test.com",
            "managers": ["admin"],
        }
        result = self.resource.meta.create_system(validated_request_data)
        self.assertEqual(result["system_id"], "bk_audit_test_system")

        # Verify the system exists in the system list
        system_list = self.resource.meta.system_list(namespace="default")
        system_ids = [system["system_id"] for system in system_list]
        self.assertIn("bk_audit_test_system", system_ids)

        # Verify the system exists in the system list (ALL)
        system_list_all = self.resource.meta.system_list_all(namespace="default")
        system_ids_all = [system["system_id"] for system in system_list_all]
        self.assertIn("bk_audit_test_system", system_ids_all)

    def test_create_system_duplicate(self):
        """Test creating a duplicate system raises SystemHasExist."""
        validated_request_data = {
            "source_type": "bk_audit",
            "instance_id": "test_system",
            "namespace": "default",
            "name": "Test System",
            "name_en": "Test System",
            "clients": ["app_code1"],
            "description": "Test description",
            "callback_url": "https://test.com",
            "managers": ["admin"],
        }
        self.resource.meta.create_system(validated_request_data)
        with self.assertRaises(SystemHasExist):
            self.resource.meta.create_system(validated_request_data)


class TestFavoriteSystem(TestCase):
    def setUp(self):
        # Create multiple test systems
        self.system1 = System.objects.create(
            system_id="bk_audit_system1",
            source_type="bk_audit",
            instance_id="system1",
            namespace="default",
            name="System 1",
            name_en="System 1",
            clients=["app_code1"],
            description="Test description",
            callback_url="https://test.com",
            managers=["admin"],
        )
        self.system2 = System.objects.create(
            system_id="bk_audit_system2",
            source_type="bk_audit",
            instance_id="system2",
            namespace="default",
            name="System 2",
            name_en="System 2",
            clients=["app_code1"],
            description="Test description",
            callback_url="https://test.com",
            managers=["admin"],
        )
        self.system3 = System.objects.create(
            system_id="bk_audit_test_system",
            source_type="bk_audit",
            instance_id="test_system",
            namespace="default",
            name="Test System",
            name_en="Test System",
            clients=["app_code1"],
            description="Test description",
            callback_url="https://test.com",
            managers=["admin"],
        )

    @mock.patch("meta.resources.wrapper_permission_field", PermissionMock.wrapper_permission_field)
    def test_favorite_system_order(self):
        """Test favoriting a system changes the order in the system list."""
        # Get initial system list (should be in creation order)
        initial_systems = self.resource.meta.system_list_all(namespace="default", with_favorite=True)
        initial_order = [system["system_id"] for system in initial_systems]
        self.assertEqual(len(initial_order), 3)

        # Favorite system3
        validated_request_data = {"system_id": "bk_audit_test_system", "favorite": True}
        self.resource.meta.favorite_system(validated_request_data)

        # Get updated system list (favorited system should be first)
        updated_systems = self.resource.meta.system_list_all(
            namespace="default",
            with_favorite=True,
            sort_keys="favorite,permission",
        )
        updated_order = [system["system_id"] for system in updated_systems]

        # Verify the favorited system is now first
        self.assertEqual(updated_order[0], "bk_audit_test_system")

        # Verify all systems are still present
        self.assertEqual(set(initial_order), set(updated_order))

        # Verify the remaining order is unchanged
        self.assertEqual(sorted(updated_order[1:]), sorted(["bk_audit_system1", "bk_audit_system2"]))

    def test_unfavorite_system(self):
        """Test unfavoriting a system."""
        validated_request_data = {"system_id": "bk_audit_test_system", "favorite": False}
        self.resource.meta.favorite_system(validated_request_data)
        favorite = SystemFavorite.objects.get(system_id="bk_audit_test_system")
        self.assertFalse(favorite.favorite)


class TestCreateAction(TestCase):
    def setUp(self):
        self.system = System.objects.create(
            system_id="bk_audit_test_system",
            source_type="bk_audit",
            instance_id="test_system",
            namespace="default",
            name="Test System",
            name_en="Test System",
            clients=["app_code1"],
            description="Test description",
            callback_url="https://test.com",
            managers=["admin"],
        )

    def test_create_action_success(self):
        """Test creating a new action successfully."""
        validated_request_data = {
            "system_id": "bk_audit_test_system",
            "action_id": "test_action",
            "name": "Test Action",
            "name_en": "Test Action",
            "sensitivity": 0,
            "type": "read",
            "version": 1,
            "description": "Test description",
            "resource_type_ids": [],
        }
        result = self.resource.meta.create_action(validated_request_data)
        self.assertEqual(result["action_id"], "test_action")

    def test_create_action_duplicate(self):
        """Test creating a duplicate action raises ActionHasExist."""
        validated_request_data = {
            "system_id": "bk_audit_test_system",
            "action_id": "test_action",
            "name": "Test Action",
            "name_en": "Test Action",
            "sensitivity": 0,
            "type": "read",
            "version": 1,
            "description": "Test description",
            "resource_type_ids": [],
        }
        self.resource.meta.create_action(validated_request_data)
        with self.assertRaises(ActionHasExist):
            self.resource.meta.create_action(validated_request_data)


class TestUpdateAction(TestCase):
    def setUp(self):
        self.system = System.objects.create(
            system_id="bk_audit_test_system",
            source_type="bk_audit",
            instance_id="test_system",
            namespace="default",
            name="Test System",
            name_en="Test System",
            clients=["app_code1"],
            description="Test description",
            callback_url="https://test.com",
            managers=["admin"],
        )
        self.action = Action.objects.create(
            system_id="bk_audit_test_system",
            action_id="test_action",
            unique_id="bk_audit_test_system_test_action",
            name="Test Action",
            name_en="Test Action",
            sensitivity=0,
            type="read",
            version=1,
            description="Test description",
        )

    def test_update_action_success(self):
        """Test updating an action successfully."""
        validated_request_data = {
            "unique_id": "bk_audit_test_system_test_action",
            "name": "Updated Action",
            "name_en": "Updated Action",
            "sensitivity": 1,
            "type": "write",
            "version": 2,
            "description": "Updated description",
            "resource_type_ids": [],
        }
        result = self.resource.meta.update_action(validated_request_data)
        self.assertEqual(result["name"], "Updated Action")


class TestBulkCreateAction(TestCase):
    def setUp(self):
        self.system = System.objects.create(
            system_id="bk_audit_test_system",
            source_type="bk_audit",
            instance_id="test_system",
            namespace="default",
            name="Test System",
            name_en="Test System",
            clients=["app_code1"],
            description="Test description",
            callback_url="https://test.com",
            managers=["admin"],
        )

    def test_bulk_create_action_success(self):
        """Test bulk creating actions successfully."""
        validated_request_data = {
            "system_id": "bk_audit_test_system",
            "actions": [
                {
                    "action_id": "test_action1",
                    "name": "Test Action 1",
                    "name_en": "Test Action 1",
                    "sensitivity": 0,
                    "type": "read",
                    "version": 1,
                    "description": "Test description",
                    "resource_type_ids": [],
                },
                {
                    "action_id": "test_action2",
                    "name": "Test Action 2",
                    "name_en": "Test Action 2",
                    "sensitivity": 0,
                    "type": "write",
                    "version": 1,
                    "description": "Test description",
                    "resource_type_ids": [],
                },
            ],
        }
        self.resource.meta.bulk_create_action(validated_request_data)


class TestDeleteAction(TestCase):
    def setUp(self):
        self.system = System.objects.create(
            system_id="bk_audit_test_system",
            source_type="bk_audit",
            instance_id="test_system",
            namespace="default",
            name="Test System",
            name_en="Test System",
            clients=["app_code1"],
            description="Test description",
            callback_url="https://test.com",
            managers=["admin"],
        )
        self.action = Action.objects.create(
            system_id="bk_audit_test_system",
            action_id="test_action",
            unique_id="bk_audit_test_system_test_action",
            name="Test Action",
            name_en="Test Action",
            sensitivity=0,
            type="read",
            version=1,
            description="Test description",
        )

    def test_delete_action_success(self):
        """Test deleting an action successfully."""
        validated_request_data = {"unique_id": "bk_audit_test_system_test_action"}
        self.resource.meta.delete_action(validated_request_data)
        with self.assertRaises(Action.DoesNotExist):
            Action.objects.get(unique_id="bk_audit_test_system_test_action")
