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

from datetime import timedelta

from bk_resource import api, resource
from django.db.models import Max
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy

from api.bk_log.constants import INDEX_SET_ID
from apps.exceptions import MetaConfigNotExistException
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig, System
from apps.meta.permissions import SearchLogPermission
from apps.permission.handlers.actions import ActionEnum
from services.web.databus.constants import (
    DEFAULT_STORAGE_CONFIG_KEY,
    PluginSceneChoices,
)
from services.web.databus.models import CollectorPlugin
from services.web.query.serializers import (
    EsQueryAttrSerializer,
    EsQuerySearchAllAttrSerializer,
    EsQuerySearchAttrSerializer,
    FieldMapRequestSerializer,
    QuerySearchResponseSerializer,
)
from services.web.query.utils.es_search import (
    empty_es_search_page,
    es_config_id,
    search_es_page,
)
from services.web.query.utils.field_map import FieldMapHandler

from .base import QueryBaseResource, SearchDataParser


class EsQueryResource(QueryBaseResource):
    RequestSerializer = EsQueryAttrSerializer

    def perform_request(self, validated_request_data):
        config_scope = {
            "config_level": ConfigLevelChoices.NAMESPACE.value,
            "instance_key": validated_request_data["namespace"],
        }
        validated_request_data.update(
            storage_cluster_id=es_config_id(
                GlobalMetaConfig.get(DEFAULT_STORAGE_CONFIG_KEY, default=None, **config_scope)
            ),
            index_set_id=es_config_id(GlobalMetaConfig.get(INDEX_SET_ID, default=None, **config_scope)),
            use_time_range=True,
        )
        return api.bk_log.es_query_search(**validated_request_data)  # scene=log_es_search


class SearchAllResource(QueryBaseResource, SearchDataParser):
    name = gettext_lazy("搜索(All)")
    RequestSerializer = EsQuerySearchAllAttrSerializer
    serializer_class = QuerySearchResponseSerializer

    def perform_request(self, validated_request_data):
        config = CollectorPlugin.objects.filter(
            namespace=validated_request_data["namespace"], plugin_scene=PluginSceneChoices.COLLECTOR.value
        ).aggregate(retention=Max("retention"), created_at=Max("created_at"))
        if not config["retention"] or config["retention"] < 0:
            raise MetaConfigNotExistException(message=gettext("操作日志保留期配置无效。"))
        earliest_start = max(config["created_at"], timezone.now() - timedelta(days=config["retention"]))
        return search_es_page(
            validated_request_data,
            earliest_start=earliest_start,
            fetch=resource.query.es_query,
            parse_data=self.parse_data,
        )


class SearchResource(SearchAllResource):
    name = gettext_lazy("搜索")
    RequestSerializer = EsQuerySearchAttrSerializer
    serializer_class = QuerySearchResponseSerializer
    audit_action = ActionEnum.SEARCH_REGULAR_EVENT

    def perform_request(self, validated_request_data):
        authorized_systems = SearchLogPermission.get_scope_auth_systems(
            scope_type=validated_request_data["scope_type"],
            scope_id=validated_request_data.get("scope_id"),
            username=self.get_request_username(),
        )
        namespace_systems = list(
            System.objects.filter(namespace=validated_request_data["namespace"], system_id__in=authorized_systems)
            .exclude(system_id="")
            .values_list("system_id", flat=True)
        )
        if not namespace_systems:
            return empty_es_search_page(validated_request_data)
        validated_request_data["filter"].append(
            {
                "field": "system_id",
                "operator": "is one of",
                "value": namespace_systems,
                "condition": "and",
                "type": "field",
            }
        )
        return super().perform_request(validated_request_data)


class FieldMapResource(QueryBaseResource):
    name = gettext_lazy("字段列表")
    RequestSerializer = FieldMapRequestSerializer

    def perform_request(self, validated_request_data):
        SearchLogPermission.any_search_log_permission(validated_request_data["namespace"])
        return FieldMapHandler(**validated_request_data).field_map
