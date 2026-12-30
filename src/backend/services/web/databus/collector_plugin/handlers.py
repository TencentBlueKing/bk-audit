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
from typing import List, Optional, Tuple

from bk_resource import resource
from bk_resource.settings import bk_resource_settings
from bk_resource.utils.common_utils import uniqid
from django.conf import settings
from django.utils.translation import gettext

from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from apps.meta.utils.fields import (
    BKBASE_STORAGE_UNIQUE_KEYS,
    BKDATA_ES_TYPE_MAP,
    DYNAMIC_JSON_FIELDS,
    EXT_FIELD_CONFIG,
    FIELD_TYPE_OBJECT,
    FIELD_TYPE_STRING,
    REPORT_TIME,
    STANDARD_FIELDS,
    START_TIME,
    VERSION_ID,
)
from services.web.bkbase import clean as bkbase_clean
from services.web.bkbase import source as bkbase_source
from services.web.bkbase import storage as bkbase_storage
from services.web.bkbase.common import get_bkbase_context, get_bkbase_version
from services.web.bkbase.constants import BKBaseVersion
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.databus.constants import (
    DEFAULT_DATA_ENCODING,
    DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY,
    DEFAULT_STORAGE_CONFIG_KEY,
    DEFAULT_TIME_FORMAT,
    DEFAULT_TIME_LEN,
    DEFAULT_TIME_ZONE,
    DORIS_EVENT_BKBASE_RT_ID_KEY,
    DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
    DORIS_EVENT_STORAGE_CONFIG_KEY,
    REPLICA_WRITE_INDEX_SET_CONFIG_KEY,
    REPLICA_WRITE_INDEX_SET_ID,
)
from services.web.databus.exceptions import MultiOrNoneRawDataError
from services.web.databus.models import CollectorPlugin
from services.web.risk.constants import EventMappingFields


class PluginEtlHandler:
    def __init__(self, collector_plugin_id: Optional[int] = None, plugin: Optional[CollectorPlugin] = None):
        if plugin is None:
            if collector_plugin_id is None:
                raise ValueError("collector_plugin_id or plugin must be provided")
            plugin = CollectorPlugin.objects.get(collector_plugin_id=collector_plugin_id)
        self.plugin: CollectorPlugin = plugin
        self.bkbase_labels: List[str] = []

    def create_or_update(self, *, raise_errors=False, deploy_retry_steps: dict | None = None) -> None:
        """由Service推进清洗和入库，受理与运行分别处理。"""
        return bkbase_clean.configure_plugin(self, raise_errors=raise_errors, deploy_retry_steps=deploy_retry_steps)

    def create_or_update_storage(self) -> None:
        main_storage_params, replica_storage_params = self.build_storage_config()
        # 创建合流入库物理表名
        table_id = f"{settings.DEFAULT_BK_BIZ_ID}_{self.get_table_id()}"
        main_storage_params["physical_table_name"] = f"write_{{yyyyMMdd}}_{table_id}"

        # 创建入库
        if not self.plugin.has_storage:
            bkbase_storage.databus_storages_post(main_storage_params)
            self.plugin.has_storage = True
            self.plugin.save(update_fields=["has_storage"])
        # 更新入库
        else:
            main_storage_params.update({"result_table_id": self.plugin.bkbase_table_id})
            bkbase_storage.databus_storages_put(main_storage_params)

        if replica_storage_params:
            if not self.plugin.has_replica_storage:
                bkbase_storage.databus_storages_post(replica_storage_params)
                self.plugin.has_replica_storage = True
                self.plugin.save(update_fields=["has_replica_storage"])
            else:
                replica_storage_params.update({"result_table_id": self.plugin.bkbase_table_id})
                bkbase_storage.databus_storages_put(replica_storage_params)

            replica_storage_params["bkbase_result_table_id"] = self.plugin.result_table_id
            GlobalMetaConfig.set(
                REPLICA_WRITE_INDEX_SET_CONFIG_KEY,
                replica_storage_params,
                config_level=ConfigLevelChoices.NAMESPACE.value,
                instance_key=self.plugin.namespace,
            )
            GlobalMetaConfig.set(
                REPLICA_WRITE_INDEX_SET_ID,
                replica_storage_params["bkbase_result_table_id"],
                config_level=ConfigLevelChoices.NAMESPACE.value,
                instance_key=self.plugin.namespace,
            )

    def create_or_update_clean(self) -> None:
        """复用业务规则配置，Service处理版本流程。"""
        return bkbase_clean.configure_clean(self.plugin, self.build_clean_config(), rt_owner=True)

    def get_config_name(self) -> str:
        return self.plugin.collector_plugin_name_en.lower()

    def get_table_id(self) -> str:
        return "bklog_{}".format(self.plugin.collector_plugin_name_en.lower())

    def build_clean_config(self) -> dict:
        """
        构建清洗配置
        """

        config = {
            "bk_biz_id": settings.DEFAULT_BK_BIZ_ID,
            "bk_username": bk_resource_settings.PLATFORM_AUTH_ACCESS_USERNAME,
            "clean_config_name": self.get_config_name(),
            "description": self.get_config_name(),
            "fields": self.get_fields(),
            "json_config": self.get_clean_json_config(),
            "raw_data_id": self.get_bk_data_id(),
            "result_table_name": self.get_table_id(),
            "result_table_name_alias": self.get_table_id(),
        }
        return config

    def get_doris_storage_cluster(self) -> str:
        """
        获取 Doris 存储集群
        """

        replica_config = GlobalMetaConfig.get(
            DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=self.plugin.namespace,
        )
        if not replica_config:
            return ""
        return replica_config["bkbase_cluster_id"]

    def build_storage_config(self) -> Tuple[dict, Optional[dict]]:
        # 主存储入库参数
        main_default_cluster_id = int(
            GlobalMetaConfig.get(
                DEFAULT_STORAGE_CONFIG_KEY,
                config_level=ConfigLevelChoices.NAMESPACE.value,
                instance_key=self.plugin.namespace,
            )
        )
        clusters = resource.databus.storage.storage_list(namespace=self.plugin.namespace)
        matches = [item for item in clusters if item["cluster_config"]["cluster_id"] == main_default_cluster_id]
        if len(matches) != 1:
            raise BKBaseResourceMappingError(message="Default BKLog storage cluster must match exactly one cluster")
        cluster_info = matches[0]
        bkbase_cluster_id = cluster_info["cluster_config"].get("custom_option", {}).get("bkbase_cluster_id")
        if not isinstance(bkbase_cluster_id, str) or not bkbase_cluster_id.strip():
            raise BKBaseResourceMappingError(message="BKLog storage cluster has no BKBase cluster mapping")
        # 更新入库字段
        es_fields = self.get_es_fields()
        # 获取主存储入库参数（目前为ES）
        main_storage_params = {
            "bk_biz_id": settings.DEFAULT_BK_BIZ_ID,
            "raw_data_id": self.get_bk_data_id(),
            "data_type": "clean",
            "result_table_name": self.get_table_id(),
            "result_table_name_alias": self.get_table_id(),
            "storage_type": "es",
            "storage_cluster": bkbase_cluster_id,
            "expires": "7d",  # 无效，实际由metadata控制
            "fields": es_fields,
            "config": {"has_unique_key": True},
            "from_raw_data": False,
        }

        # 双写存储入库参数
        bkbase_doris_cluster_id = self.get_doris_storage_cluster()
        # 更新入库字段
        replica_fields = self.get_doris_fields()
        for field in replica_fields:
            field["physical_field"] = field["field_name"]
            # 计算平台无法识别 is_dimension 配置，使用 is_doc_values 配置
            field["is_doc_values"] = field.get("is_dimension", False)
        # 获取双写存储入库参数（目前为Doris
        if not bkbase_doris_cluster_id:
            replica_storage_params = {}
        else:
            replica_storage_params = {
                "bk_biz_id": settings.DEFAULT_BK_BIZ_ID,
                "raw_data_id": self.get_bk_data_id(),
                "data_type": "clean",
                "result_table_name": self.get_table_id(),
                "result_table_name_alias": self.get_table_id(),
                "storage_type": "doris",
                "storage_cluster": bkbase_doris_cluster_id,
                "expires": "365d",  # 无效，实际由metadata控制
                "fields": replica_fields,
                "config": {"dimension_table": False, "data_model": "duplicate_table", "is_profiling": False},
            }
        if get_bkbase_version() == BKBaseVersion.V4:
            binding = self.plugin.bkbase_v4_resources or {}
            physical = binding.get("physical_targets", {}).get("main")
            if physical is None and not binding.get("storages", {}).get("main") and not self.plugin.has_storage:
                table_id = f"{settings.DEFAULT_BK_BIZ_ID}_{self.get_table_id()}"
                physical = f"write_%Y%m%d_{table_id}"
            if physical is not None:
                main_storage_params["physical_table_name"] = physical
            # 旧 Plugin.retention 可能是迁移回填值，以本次已读取的 BKLog metadata 为准。
            retention = (
                cluster_info["cluster_config"]
                .get("custom_option", {})
                .get("setup_config", {})
                .get("retention_days_default")
            )
            main_storage_params.pop("expires")
            if retention is not None:
                if (
                    not isinstance(retention, int)
                    or isinstance(retention, bool)
                    or (retention <= 0 and retention != -1)
                ):
                    raise BKBaseResourceMappingError(message="Invalid BKLog metadata storage retention")
                main_storage_params["expires"] = retention
            if replica_storage_params:
                replica_storage_params.pop("expires", None)
                if settings.LOG_DORIS_EXPIRES:
                    replica_storage_params["expires"] = settings.LOG_DORIS_EXPIRES
        return main_storage_params, replica_storage_params

    @classmethod
    def get_fields(cls) -> List[dict]:
        """
        清洗规则对应的字段列表
        """

        fields = cls.get_build_in_fields()
        fields.extend(
            [
                {
                    "field_name": field.field_name,
                    "field_type": BKDATA_ES_TYPE_MAP.get(field.field_type, FIELD_TYPE_STRING),
                    "field_alias": str(field.description or field.alias_name or field.field_name),
                    "is_dimension": field.is_dimension,
                    "field_index": index,
                    "is_json": field.is_json,
                    "is_key": bool(field.field_name in BKBASE_STORAGE_UNIQUE_KEYS),
                    "__field_type": field.field_type,  # 原始字段类型，用来进行字段类型判断
                }
                for index, field in enumerate([*STANDARD_FIELDS, EXT_FIELD_CONFIG])
                if field.field_name not in [REPORT_TIME.field_name, VERSION_ID.field_name]
            ]
        )
        fields.extend(
            [
                {
                    "field_name": "log",
                    "field_type": "text",
                    "field_alias": gettext("原始日志"),
                    "is_dimension": False,
                    "field_index": 1,
                },
                {
                    "field_name": "iterationIndex",
                    "field_type": "long",
                    "field_alias": gettext("迭代ID"),
                    "is_dimension": False,
                    "field_index": 2,
                },
            ]
        )
        # 需要使用确定的FieldIndex避免合流失败
        return [{**field, "field_index": index} for index, field in enumerate(fields, 1)]

    @classmethod
    def get_es_fields(cls) -> List[dict]:
        fields = cls.get_fields()
        es_not_json_field_names = {field.field_name for field in DYNAMIC_JSON_FIELDS}
        for field in fields:
            field["physical_field"] = field["field_name"]
            # 计算平台无法识别 is_dimension 配置，使用 is_doc_values 配置
            field["is_doc_values"] = field.get("is_dimension", False)
            if field["field_name"] in es_not_json_field_names:
                field["is_json"] = False
        return fields

    @classmethod
    def get_doris_fields(cls) -> List[dict]:
        fields = cls.get_fields()
        extra_info = {}
        for field in [*STANDARD_FIELDS, EXT_FIELD_CONFIG]:
            extra_info[field.field_name] = {'is_index': field.is_index, 'is_zh_analyzed': field.is_zh_analyzed}
        dynamic_json_fields = {field.field_name for field in DYNAMIC_JSON_FIELDS}
        for field in fields:
            if field["field_name"] in extra_info:
                field.update(extra_info[field["field_name"]])
            if field["field_name"] in ('log',):
                field["is_zh_analyzed"] = True
            if field.get('is_zh_analyzed'):
                field.pop("is_analyzed", None)
            # 在计算平台支持标准json类型之前，is_json置为False防止创建variant类型
            if field["field_name"] in dynamic_json_fields:
                field["is_json"] = False
        return fields

    @classmethod
    def get_build_in_fields(cls) -> List[dict]:
        fields = [
            {
                "field_name": "cloudId",
                "field_type": "int",
                "field_alias": gettext("云区域ID"),
                "is_dimension": True,
                "field_index": 5,
                "option": {"path": "cloudid"},
            },
            {
                "field_name": "serverIp",
                "field_type": "string",
                "field_alias": gettext("ip"),
                "is_dimension": True,
                "field_index": 6,
                "option": {"path": "ip"},
            },
            {
                "field_name": "path",
                "field_type": "string",
                "field_alias": gettext("日志路径"),
                "is_dimension": True,
                "field_index": 7,
                "option": {"path": "filename"},
            },
            {
                "field_name": "gseIndex",
                "field_type": "long",
                "field_alias": gettext("gse索引"),
                "field_index": 8,
                "is_dimension": True,
                "option": {"path": "gseindex"},
            },
            {
                "field_name": "time",
                "field_type": "long",
                "field_alias": gettext("time"),
                "is_dimension": True,
                "field_index": 9,
                "option": {"path": "time"},
            },
            {
                "field_name": REPORT_TIME.field_name,
                "field_type": REPORT_TIME.field_type,
                "field_alias": str(REPORT_TIME.description),
                "is_dimension": REPORT_TIME.is_dimension,
                "field_index": 10,
                "option": {"path": "time"},
            },
        ]
        return fields

    def get_bk_data_id(self) -> int:
        if get_bkbase_version() == BKBaseVersion.V4:
            binding = self.plugin.bkbase_v4_resources or {}
            if any(key in binding for key in ("data_source", "data_id", "source_raw_data_id")):
                identity = {"bk_biz_id": self.plugin.bkdata_biz_id} if "source_bk_biz_id" in binding else {}
                return bkbase_source.bound_plugin_raw_id(get_bkbase_context(), binding, **identity)
        params = {
            "bk_biz_id": settings.DEFAULT_BK_BIZ_ID,
            "raw_data_name__icontains": self.plugin.collector_plugin_name_en,
        }
        if get_bkbase_version() == BKBaseVersion.V4:
            params["include_binding"] = True
            params["bk_biz_id"] = self.plugin.bkdata_biz_id
        resp = bkbase_source.get_rawdata_list(**params)
        # 非一条数据则表示没有匹配上，需要报错提示
        if len(resp) != 1:
            raise MultiOrNoneRawDataError()
        if get_bkbase_version() == BKBaseVersion.V4:
            bkbase_source.bind_source(self.plugin, resp[0]["_bkbase_v4_binding"])
        return resp[0]["id"]

    def get_label(self) -> str:
        """
        获取解析每一层级的 label
        """

        label = "label{}".format(uniqid()[:5])
        if label in self.bkbase_labels:
            return self.get_label()
        self.bkbase_labels.append(label)
        return label

    def assign_bkbase(self, field: dict) -> dict:
        return {"type": field["field_type"], "assign_to": field["field_name"], "key": field["field_name"]}

    @classmethod
    def get_clean_time_config(cls) -> dict:
        """
        获取清洗时间配置
        """
        return {
            "time_format": DEFAULT_TIME_FORMAT,
            "timezone": DEFAULT_TIME_ZONE,
            "time_field_name": START_TIME.field_name,
            "output_field_name": "timestamp",
            "timestamp_len": DEFAULT_TIME_LEN,
            "encoding": "UTF-8",
        }

    def get_clean_json_config(self) -> str:
        """
        获取清洗规则 JSON 配置
        """

        config = {
            "extract": {
                "type": "fun",
                "method": "from_json",
                "result": "json_data",
                "label": self.get_label(),
                "args": [],
                "next": {
                    "type": "branch",
                    "name": "",
                    "label": None,
                    "next": [
                        # 赋值非JSON内容
                        {
                            "type": "assign",
                            "subtype": "assign_obj",
                            "label": self.get_label(),
                            "assign": self.assign_normal_fields(),
                            "next": None,
                        },
                        # 赋值JSON内容
                        {
                            "type": "assign",
                            "subtype": "assign_json",
                            "label": self.get_label(),
                            "assign": self.assign_json_fields(),
                            "next": None,
                        },
                    ],
                },
            },
            "conf": self.get_clean_time_config(),
        }
        return json.dumps(config)

    def assign_normal_fields(self) -> List[dict]:
        fields = []
        for field in self.get_fields():
            if field.get("__field_type") != FIELD_TYPE_OBJECT:
                fields.append(self.assign_bkbase(field))
        return fields

    def assign_json_fields(self) -> List[dict]:
        fields = []
        for field in self.get_fields():
            if field.get("__field_type") == FIELD_TYPE_OBJECT:
                fields.append(self.assign_bkbase(field))
        return fields


class EventCollectorEtlHandler(PluginEtlHandler):
    def create_or_update_storage(self) -> None:
        # 更新/创建存储配置
        storage_config = self.build_event_storage_config()
        if self.plugin.has_storage and self.plugin.bkbase_table_id:
            storage_config.update({"result_table_id": self.plugin.bkbase_table_id})
            bkbase_storage.databus_storages_put(storage_config)
        else:
            bkbase_storage.databus_storages_post(storage_config)
            self.plugin.has_storage = True
            self.plugin.save(update_fields=["has_storage"])

        # 更新全局配置：存储配置+事件RT,物理表 用于后续使用
        GlobalMetaConfig.set(
            DORIS_EVENT_STORAGE_CONFIG_KEY,
            storage_config,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=self.plugin.namespace,
        )
        GlobalMetaConfig.set(
            DORIS_EVENT_BKBASE_RT_ID_KEY,
            self.plugin.result_table_id,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=self.plugin.namespace,
        )
        GlobalMetaConfig.set(
            DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
            storage_config["physical_table_name"],
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=self.plugin.namespace,
        )

    @classmethod
    def get_fields(cls) -> List[dict]:
        """
        获取字段
        """

        fields: List[dict] = []
        event_fields = EventMappingFields().storage_fields
        for index, field in enumerate(event_fields, 1):
            field_dict = {
                "field_name": field.field_name,
                "field_type": BKDATA_ES_TYPE_MAP.get(field.field_type, field.field_type),
                "field_alias": str(field.description or field.alias_name or field.field_name),
                "is_dimension": field.is_dimension,
                "is_json": field.is_json,
                "field_index": index,
                "is_index": field.is_index,
                "__field_type": field.field_type,  # 原始字段类型，用来进行字段类型判断
            }
            fields.append(field_dict)
        return fields

    @classmethod
    def get_doris_fields(cls) -> List[dict]:
        """
        获取 Doris 字段
        """

        doris_fields = []
        dynamic_json_fields = {field.field_name for field in EventMappingFields.dynamic_json_fields()}
        for field in cls.get_fields():
            field_copy = {k: v for k, v in field.items() if k not in {"__field_type"}}
            field_copy.update(
                {
                    "physical_field": field["field_name"],  # 物理字段名
                    "is_doc_values": field["is_dimension"],  # 计算平台无法识别 is_dimension 配置，使用 is_doc_values 配置
                }
            )
            # 动态 JSON 字段 不能设置 is_json 配置(Variant类型)，需要设置 is_original_json 配置
            if field["field_name"] in dynamic_json_fields:
                field_copy.update(
                    {
                        "is_json": False,
                        "is_original_json": True,
                    }
                )
            doris_fields.append(field_copy)
        return doris_fields

    @classmethod
    def get_clean_time_config(cls) -> dict:
        """
        获取清洗时间配置
        """

        return {
            "time_format": DEFAULT_TIME_FORMAT,
            "timezone": DEFAULT_TIME_ZONE,
            "time_field_name": EventMappingFields.EVENT_TIME.field_name,
            "output_field_name": "timestamp",
            "timestamp_len": DEFAULT_TIME_LEN,
            "encoding": DEFAULT_DATA_ENCODING,
        }

    def get_physical_table_name(self) -> str:
        """
        获取物理表名
        """

        table_id = CollectorPlugin.make_table_id(settings.DEFAULT_BK_BIZ_ID, self.plugin.collector_plugin_name_en)
        return f"mapleleaf_{table_id}"

    def build_event_storage_config(self) -> dict:
        """
        构建事件存储配置
        """

        cluster_id = self.get_doris_storage_cluster()
        fields = self.get_doris_fields()
        params = {
            "bk_biz_id": settings.DEFAULT_BK_BIZ_ID,
            "raw_data_id": self.get_bk_data_id(),
            "data_type": "clean",
            "result_table_name": self.get_table_id(),
            "result_table_name_alias": self.get_table_id(),
            "storage_type": "doris",
            "storage_cluster": cluster_id,
            "expires": settings.EVENT_DORIS_EXPIRES,
            "fields": fields,
            "config": {"dimension_table": False, "data_model": "duplicate_table", "is_profiling": False},
            "physical_table_name": self.get_physical_table_name(),
        }
        if get_bkbase_version() == BKBaseVersion.V4:
            binding = self.plugin.bkbase_v4_resources or {}
            saved = GlobalMetaConfig.get(
                DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
                config_level=ConfigLevelChoices.NAMESPACE.value,
                instance_key=self.plugin.namespace,
                default=None,
            )
            if not saved:
                saved_config = (
                    GlobalMetaConfig.get(
                        DORIS_EVENT_STORAGE_CONFIG_KEY,
                        config_level=ConfigLevelChoices.NAMESPACE.value,
                        instance_key=self.plugin.namespace,
                        default={},
                    )
                    or {}
                )
                saved = saved_config.get("physical_table_name")
            pinned = binding.get("physical_targets", {}).get("main")
            if pinned and saved and pinned != saved:
                raise BKBaseResourceMappingError(
                    message="V4 event storage configuration conflicts with its saved target"
                )
            physical = pinned or saved
            if physical:
                params["physical_table_name"] = physical
            else:
                # V4 的新目标要在 DataStorage 锁内 GET 后确认真正新建时才能生成。
                params.pop("physical_table_name")
        return params
