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
from copy import deepcopy
from unittest import mock

from apps.meta.models import System
from core.exceptions import PermissionException, ValidationError
from services.web.databus.models import CollectorPlugin
from services.web.query.utils.time_range import parse_log_time
from tests.base import TestCase
from tests.test_databus.collector_plugin.constants import PLUGIN_ID
from tests.test_query.constants import (
    BKBASE_COLLECTOR_SEARCH_API_RESP,
    COLLECTOR_SEARCH_ALL_DATA_RESP,
    COLLECTOR_SEARCH_ALL_PARAMS,
    COLLECTOR_SEARCH_CONFIG,
    COLLECTOR_SEARCH_DATA_RESP,
    COLLECTOR_SEARCH_PARAMS,
    ES_QUERY_SEARCH_API_RESP,
    FIELD_MAP_DATA,
    FIELD_MAP_PARAMS,
    GET_AUTH_SYSTEMS_API_RESP,
    PLUGIN_DATA,
    SEARCH_DATA,
    SEARCH_PARAMS,
    PermissionMock,
)


class EsQueryTest(TestCase):
    def setUp(self) -> None:
        plugin = CollectorPlugin.objects.create(**PLUGIN_DATA)
        CollectorPlugin.objects.filter(pk=plugin.pk).update(created_at=parse_log_time("2022-01-01 00:00:00"))
        System.objects.create(namespace=SEARCH_PARAMS["namespace"], system_id=self.system_id, name="Searchable")
        self.enterContext(mock.patch("django.utils.timezone.now", return_value=parse_log_time("2022-12-30 00:00:00")))

    @mock.patch(
        "query.resources.SearchLogPermission.get_scope_auth_systems",
        mock.Mock(return_value=GET_AUTH_SYSTEMS_API_RESP[1]),
    )
    @mock.patch("query.resources.resource.query.es_query", mock.Mock(return_value=ES_QUERY_SEARCH_API_RESP))
    def test_search(self):
        """SearchResource"""
        result = self.resource.query.search(**SEARCH_PARAMS)
        self.assertEqual(result, SEARCH_DATA)

    @mock.patch("query.resources.resource.query.es_query", mock.Mock(return_value=ES_QUERY_SEARCH_API_RESP))
    def test_search_all_without_scope(self):
        """SearchAllResource 不要求 scope 参数"""
        params = deepcopy(SEARCH_PARAMS)
        params.pop("scope_type")

        result = self.resource.query.search_all(**params)

        self.assertEqual(result, SEARCH_DATA)

    def test_search_all_ignores_scope_params(self):
        """SearchAllResource 收到 scope 参数时不应拼到 ES 过滤条件"""
        params = deepcopy(SEARCH_PARAMS)
        params["scope_id"] = "1"

        with mock.patch(
            "query.resources.resource.query.es_query", return_value=ES_QUERY_SEARCH_API_RESP
        ) as mock_es_query:
            self.resource.query.search_all(**params)

        request_data = mock_es_query.call_args.kwargs
        self.assertNotIn("scope_type", request_data)
        self.assertNotIn("scope_id", request_data)
        self.assertFalse(
            any(filter_item["field"] in {"scope_type", "scope_id"} for filter_item in request_data["filter"])
        )

    @mock.patch(
        "query.resources.SearchLogPermission.get_scope_auth_systems",
        mock.Mock(side_effect=PermissionException(action_name="", apply_url="", permission={})),
    )
    def test_search_of_not_authorized_systems(self):
        """SearchResource"""
        with self.assertRaises(PermissionException):
            self.resource.query.search(**SEARCH_PARAMS)

    @mock.patch("query.resources.SearchLogPermission.any_search_log_permission", PermissionMock())
    def test_field_map(self):
        """FieldMapResource"""
        result = self.resource.query.field_map(**FIELD_MAP_PARAMS)
        self.assertEqual(result, FIELD_MAP_DATA)


class CollectorQueryTest(TestCase):
    def setUp(self) -> None:
        CollectorPlugin.objects.create(**PLUGIN_DATA)

    def test_collector_search_config(self):
        """CollectorSearchConfigResource"""
        result = self.resource.query.collector_search_config()
        self.assertEqual(result, COLLECTOR_SEARCH_CONFIG)

    @mock.patch("services.web.query.resources.GlobalMetaConfig.get", mock.Mock(return_value=PLUGIN_ID))
    @mock.patch(
        "services.web.query.resources.SearchLogPermission.get_scope_auth_systems",
        mock.Mock(return_value=GET_AUTH_SYSTEMS_API_RESP[1]),
    )
    @mock.patch(
        "services.web.query.resources.api.bk_base.query_sync.bulk_request",
        mock.Mock(return_value=deepcopy(BKBASE_COLLECTOR_SEARCH_API_RESP)),
    )
    def test_collector_search(self):
        """CollectorSearchResource"""
        result = self.resource.query.collector_search(**COLLECTOR_SEARCH_PARAMS)
        self.assertEqual(result, COLLECTOR_SEARCH_DATA_RESP)

    @mock.patch("services.web.query.resources.GlobalMetaConfig.get", mock.Mock(return_value=PLUGIN_ID))
    @mock.patch(
        "services.web.query.resources.SearchLogPermission.get_scope_auth_systems",
        mock.Mock(return_value=GET_AUTH_SYSTEMS_API_RESP[1]),
    )
    @mock.patch(
        "services.web.query.resources.api.bk_base.query_sync.bulk_request",
        mock.Mock(return_value=deepcopy(BKBASE_COLLECTOR_SEARCH_API_RESP)),
    )
    def test_collector_search_all(self):
        """CollectorSearchResource"""
        result = self.resource.query.collector_search_all(**COLLECTOR_SEARCH_ALL_PARAMS)
        self.assertEqual(result, COLLECTOR_SEARCH_ALL_DATA_RESP)

    def test_collector_search_with_invalid_raw_name(self):
        """不合法字段名应返回参数校验错误，而不是抛出 KeyError"""
        invalid_params = deepcopy(COLLECTOR_SEARCH_PARAMS)
        invalid_params["conditions"] = [
            {
                "field": {"raw_name": "string", "field_type": "string"},
                "operator": "include",
                "filters": ["s1"],
            }
        ]

        with self.assertRaises(ValidationError):
            self.resource.query.collector_search(**invalid_params)


class V4CollectorCountTest(TestCase):
    @mock.patch("services.web.query.resources.GlobalMetaConfig.get", mock.Mock(return_value=PLUGIN_ID))
    @mock.patch(
        "services.web.query.resources.SearchLogPermission.get_scope_auth_systems",
        mock.Mock(return_value=GET_AUTH_SYSTEMS_API_RESP[1]),
    )
    def test_v4_count_remains_business_sql(self):
        """V4返回total_records也不替代审计COUNT SQL的总数。"""
        CollectorPlugin.objects.create(**PLUGIN_DATA)
        responses = deepcopy(BKBASE_COLLECTOR_SEARCH_API_RESP)
        responses[0]["total_records"] = 999999
        with self.settings(BKBASE_API_VERSION="v4"), mock.patch(
            "bk_resource.api.bk_base.query_sync.bulk_request", return_value=responses
        ) as query:
            result = self.resource.query.collector_search(**COLLECTOR_SEARCH_PARAMS)
        self.assertEqual(result, COLLECTOR_SEARCH_DATA_RESP)
        self.assertEqual(len(query.call_args.args[0]), 2)
        self.assertIn("count(", query.call_args.args[0][1]["sql"].lower())
