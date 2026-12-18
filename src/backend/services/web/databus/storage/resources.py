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

from collections import Counter
from copy import deepcopy

from bk_resource import api, resource
from bk_resource.utils.common_utils import ignored
from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy
from rest_framework import serializers
from rest_framework.settings import api_settings

from apps.audit.resources import AuditMixinResource
from apps.bk_crypto.crypto import asymmetric_cipher
from apps.exceptions import MetaConfigNotExistException, ParamsNotValid, StorageChanging
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from apps.permission.handlers.actions import ActionEnum
from core.redacted_log import RedactedRequestLogMixin
from services.web.bkbase import plugin_storage_switch
from services.web.bkbase.common import get_bkbase_version
from services.web.bkbase.constants import BKBaseVersion
from services.web.databus.constants import (
    COLLECTOR_PLUGIN_ID,
    DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY,
    DEFAULT_STORAGE_CONFIG_KEY,
    EMPTY_CLUSTER_ID,
    ClusterMode,
    PluginSceneChoices,
)
from services.web.databus.models import CollectorPlugin, StorageOperateLog
from services.web.databus.storage.handler.es import StorageConfig
from services.web.databus.storage.handler.redis import RedisHandler
from services.web.databus.storage.serializers import (
    CreateRedisRequestSerializer,
    CreateRedisResponseSerializer,
    StorageActivateRequestSerializer,
    StorageCreateRequestSerializer,
    StorageDeleteRequestSerializer,
    StorageListRequestSerializer,
    StorageListResponseSerializer,
    StorageUpdateRequestSerializer,
)
from services.web.entry.init.deploy_diagnostics import (
    in_deploy_init,
    log_deploy_result,
    log_identifier,
)

# todo: 当bklog和bkbase相关支持完成后，直接管理predefined/bkbase的存储


class StorageMeta(AuditMixinResource):
    tags = ["Storage"]

    @staticmethod
    def check_remote_edit_allowed(cluster_id: int) -> None:
        """预定义集群只可作为存储使用，不下发平台配置变更。"""
        if str(cluster_id) in StorageConfig.get_predefined_es():
            raise ParamsNotValid(message=gettext_lazy("预定义 ES 由平台维护，审计不能修改或删除"))

    def record_config(self, cluster_id, validated_request_data):
        StorageConfig.set_allocation_min_days(
            validated_request_data["namespace"], cluster_id, validated_request_data["allocation_min_days"]
        )


class DeleteStorageResource(StorageMeta):
    name = "删除集群"
    RequestSerializer = StorageDeleteRequestSerializer
    audit_action = ActionEnum.DELETE_STORAGE

    def perform_request(self, validated_request_data):
        self.check_remote_edit_allowed(validated_request_data["cluster_id"])
        data = api.bk_log.delete_storage(validated_request_data)
        StorageOperateLog.create(validated_request_data["cluster_id"])
        return data


class UpdateStorageResource(StorageMeta):
    name = gettext_lazy("更新集群")
    RequestSerializer = StorageUpdateRequestSerializer
    audit_action = ActionEnum.EDIT_STORAGE

    def perform_request(self, validated_request_data):
        if not validated_request_data["pre_defined"]:
            self.check_remote_edit_allowed(validated_request_data["cluster_id"])
        password = validated_request_data["auth_info"]["password"]
        if password:
            validated_request_data["auth_info"]["password"] = asymmetric_cipher.decrypt(password)
        data = None
        if not validated_request_data["pre_defined"]:
            data = api.bk_log.update_storage(validated_request_data)
        StorageOperateLog.create(validated_request_data["cluster_id"])
        self.record_config(
            data["cluster_config"]["cluster_id"] if data else validated_request_data["cluster_id"],
            validated_request_data,
        )
        # 更新采集插件
        namespace = validated_request_data["namespace"]
        plugins = CollectorPlugin.objects.filter(
            namespace=namespace, plugin_scene__in=[PluginSceneChoices.COLLECTOR.value]
        )
        if get_bkbase_version() == BKBaseVersion.V4:
            plugin_storage_switch.mark_config_update(plugins)
        else:
            plugins.update(storage_changed=True)
        return data


class StorageActivateResource(StorageMeta):
    name = gettext_lazy("设置默认集群")
    RequestSerializer = StorageActivateRequestSerializer
    serializer_class = serializers.IntegerField

    @transaction.atomic
    def perform_request(self, validated_request_data):
        if cache.get("celery:change_storage_cluster"):
            raise StorageChanging()
        # 设置默认集群
        namespace = validated_request_data["namespace"]
        purpose = validated_request_data["cluster_mode"]
        if purpose == ClusterMode.MAIN:
            key, target = DEFAULT_STORAGE_CONFIG_KEY, validated_request_data["cluster_id"]
        else:
            key = DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY
            target = validated_request_data.get("config") or {"cluster_id": validated_request_data["cluster_id"]}
        # 设置采集插件
        plugins = CollectorPlugin.objects.filter(
            namespace=namespace, plugin_scene__in=[PluginSceneChoices.COLLECTOR.value]
        )
        is_v4 = get_bkbase_version() == BKBaseVersion.V4
        if is_v4:
            plugin_storage_switch.reserve(plugins, namespace=namespace, purpose=purpose, target=target)
        GlobalMetaConfig.set(key, target, config_level=ConfigLevelChoices.NAMESPACE.value, instance_key=namespace)
        if not is_v4:
            plugins.update(storage_changed=True)
        return validated_request_data["cluster_id"]


class StorageListResource(StorageMeta):
    name = gettext_lazy("集群列表")
    RequestSerializer = StorageListRequestSerializer
    ResponseSerializer = StorageListResponseSerializer
    many_response_data = True
    audit_action = ActionEnum.LIST_STORAGE

    def _check_filter_clusters(self, cluster: dict, validated_request_data: dict, *, predefined=False) -> bool:
        namespace = validated_request_data["namespace"]
        condition_namespace = (
            predefined or cluster["cluster_config"].get("custom_option", {}).get("cluster_namespace") == namespace
        )
        if not validated_request_data.get("keyword"):
            return condition_namespace
        keyword = validated_request_data["keyword"]
        name = cluster["cluster_config"].get("cluster_name", "")
        domain = cluster["cluster_config"].get("domain_name", "")
        condition_keyword = name.find(keyword) != -1 or domain.find(keyword) != -1
        return condition_namespace and condition_keyword

    @staticmethod
    def _apply_predefined(cluster: dict, namespace: str, configured_bkbase_id: str) -> dict | None:
        """只在读取时采用预定义绑定，不把本地配置写回 BKLog。"""
        option = cluster["cluster_config"].get("custom_option") or {}
        label = option.get("cluster_namespace")
        remote_bkbase_id = option.get("bkbase_cluster_id")
        biz_id = str(settings.DEFAULT_BK_BIZ_ID)
        reason = None
        if str(option.get("bk_biz_id")) != biz_id or str(cluster.get("bk_biz_id")) != biz_id:
            reason = "BKLog 业务归属不符"
        elif label not in (None, "", namespace):
            reason = "BKLog 空间标签不符"
        elif remote_bkbase_id and configured_bkbase_id and str(remote_bkbase_id) != configured_bkbase_id:
            reason = "BKLog 返回的 BKBase ID 与部署声明冲突"
        if in_deploy_init():
            if reason is None:
                if remote_bkbase_id:
                    decision = "使用 BKLog 返回的 BKBase ID"
                elif configured_bkbase_id:
                    decision = "BKLog 未返回 BKBase ID，复用部署声明 BKAPP_INIT_ES_CONFIG"
                else:
                    decision = "缺少 BKBase ID；请核对 BKLog 登记或 BKAPP_INIT_ES_CONFIG"
            else:
                decision = f"未复用预建 ES：{reason}"
            log_deploy_result(
                "InitEs",
                namespace,
                "BKLog ID=%s，%s；%s（BKLog BKBase ID=%s，声明 BKBase ID=%s）。",
                log_identifier(cluster["cluster_config"]["cluster_id"]),
                f"空间标签={log_identifier(label)}" if label else "空间标签未返回",
                decision,
                log_identifier(remote_bkbase_id),
                log_identifier(configured_bkbase_id),
            )
        if reason is not None:
            return None
        cluster = deepcopy(cluster)
        cluster["cluster_config"]["cluster_id"] = int(cluster["cluster_config"]["cluster_id"])
        option = cluster["cluster_config"]["custom_option"]
        if not label:
            option.pop("cluster_namespace", None)
        if not remote_bkbase_id:
            option.pop("bkbase_cluster_id", None)
            if configured_bkbase_id:
                option["bkbase_cluster_id"] = configured_bkbase_id
        cluster["auth_info"] = {"username": "", "password": ""}
        return cluster

    def _update_default_option(self, default_cluster_id: int, cluster: dict, namespace: str) -> dict:
        option = cluster["cluster_config"]["custom_option"].get("option", {})
        option.update(
            {
                "is_default": bool(cluster["cluster_config"]["cluster_id"] == default_cluster_id),
                "updater": "",
                "update_at": "",
                "creator": "",
                "create_at": "",
            }
        )
        update_log = StorageOperateLog.objects.filter(cluster_id=cluster["cluster_config"]["cluster_id"]).first()
        if update_log:
            option.update(
                {
                    "updater": update_log.operator,
                    "update_at": update_log.operate_at.astimezone(timezone.get_default_timezone()).strftime(
                        api_settings.DATETIME_FORMAT
                    ),
                }
            )
        create_log = StorageOperateLog.objects.filter(cluster_id=cluster["cluster_config"]["cluster_id"]).last()
        if create_log:
            option.update(
                {
                    "creator": create_log.operator,
                    "create_at": create_log.operate_at.astimezone(timezone.get_default_timezone()).strftime(
                        api_settings.DATETIME_FORMAT
                    ),
                }
            )
        cluster["cluster_config"]["custom_option"]["option"] = option
        cluster["cluster_config"]["custom_option"]["allocation_min_days"] = StorageConfig.get_allocation_min_days(
            namespace, cluster["cluster_config"]["cluster_id"]
        )
        return cluster

    def perform_request(self, validated_request_data):
        namespace = validated_request_data["namespace"]
        bk_log_clusters = api.bk_log.get_storages(**validated_request_data)
        try:
            default_cluster_id = int(
                GlobalMetaConfig.get(
                    DEFAULT_STORAGE_CONFIG_KEY,
                    config_level=ConfigLevelChoices.NAMESPACE.value,
                    instance_key=namespace,
                )
            )
        except MetaConfigNotExistException:
            default_cluster_id = EMPTY_CLUSTER_ID
        predefined_es = StorageConfig.get_predefined_es()
        deploying = in_deploy_init()
        counts = (
            Counter(str(row["cluster_config"]["cluster_id"]) for row in bk_log_clusters)
            if predefined_es or deploying
            else {}
        )
        clusters = []
        for cluster in bk_log_clusters:
            cluster_id = str(cluster["cluster_config"]["cluster_id"])
            declarations = predefined_es.get(cluster_id)
            if declarations:
                if counts[cluster_id] != 1 or len(declarations) != 1 or declarations[0][0] != namespace:
                    if deploying and (
                        cluster_id == str(default_cluster_id) or any(space == namespace for space, _ in declarations)
                    ):
                        log_deploy_result(
                            "InitEs",
                            namespace,
                            "BKLog ID=%s 未复用：返回记录或部署声明不唯一，或声明不属于当前空间。",
                            log_identifier(cluster_id),
                        )
                    continue
                cluster = self._apply_predefined(cluster, namespace, declarations[0][1])
                if cluster is None:
                    continue
            matches = self._check_filter_clusters(cluster, validated_request_data, predefined=bool(declarations))
            if matches:
                clusters.append(self._update_default_option(default_cluster_id, cluster, namespace))
            if deploying and not declarations and cluster_id == str(default_cluster_id):
                option = cluster["cluster_config"].get("custom_option") or {}
                log_deploy_result(
                    "InitEs",
                    namespace,
                    "BKLog ID=%s，空间标签=%s，BKBase ID=%s；%s。",
                    log_identifier(cluster_id),
                    log_identifier(option.get("cluster_namespace")),
                    log_identifier(option.get("bkbase_cluster_id")),
                    "符合当前列表筛选" if matches else "未通过当前空间或关键字筛选；无预建声明可供复用",
                )
        if deploying:
            targets = {
                cluster_id
                for cluster_id, declarations in predefined_es.items()
                if any(space == namespace for space, _ in declarations)
            }
            if default_cluster_id != EMPTY_CLUSTER_ID:
                targets.add(str(default_cluster_id))
            if missing := targets - counts.keys():
                log_deploy_result(
                    "InitEs",
                    namespace,
                    "本次 BKLog 列表未返回声明或本地默认绑定的 BKLog ID=%s；请核对 BKLog 可见范围。",
                    "、".join(log_identifier(cluster_id) for cluster_id in sorted(missing)),
                )
            log_deploy_result(
                "InitEs",
                namespace,
                "BKLog 列表返回 %s 项，当前筛选保留 %s 项。",
                len(bk_log_clusters),
                len(clusters),
            )
        return clusters


class CreateStorageResource(StorageMeta):
    name = gettext_lazy("创建集群")
    RequestSerializer = StorageCreateRequestSerializer
    serializer_class = serializers.IntegerField
    audit_action = ActionEnum.CREATE_STORAGE

    @transaction.atomic()
    def perform_request(self, validated_request_data):
        password = validated_request_data["auth_info"]["password"]
        if password:
            validated_request_data["auth_info"]["password"] = asymmetric_cipher.decrypt(password)
        pre_defined = validated_request_data.pop("pre_defined", False)
        if pre_defined:
            data = validated_request_data['pre_defined_extra_config']["cluster_id"]
        else:
            data = api.bk_log.create_storage(validated_request_data)
        StorageOperateLog.create(data)
        self.record_config(data, validated_request_data)
        try:
            GlobalMetaConfig.get(
                DEFAULT_STORAGE_CONFIG_KEY,
                config_level=ConfigLevelChoices.NAMESPACE.value,
                instance_key=validated_request_data["namespace"],
            )
        except MetaConfigNotExistException:
            with ignored(StorageChanging):
                resource.databus.storage.storage_activate(
                    namespace=validated_request_data["namespace"], cluster_id=data
                )
        if (
            GlobalMetaConfig.get(
                COLLECTOR_PLUGIN_ID,
                config_level=ConfigLevelChoices.NAMESPACE.value,
                instance_key=validated_request_data["namespace"],
                default=None,
            )
            is None
        ):
            resource.databus.collector_plugin.create_plugin(
                namespace=validated_request_data["namespace"], is_default=True
            )
        return data


class CreateOrUpdateRedisResource(RedactedRequestLogMixin, StorageMeta):
    name = gettext_lazy("创建或更新Redis")
    RequestSerializer = CreateRedisRequestSerializer
    ResponseSerializer = CreateRedisResponseSerializer

    def perform_request(self, validated_request_data):
        # 评审 P2（BKSEC 1578945）：不加 decrypt 对齐位——init_redis 以明文直传共用本资源，
        # 开启 BKCRYPTO 时明文会被当密文解密导致初始化失败；ES 链路的 decrypt 前有
        # adapt_auth_password 前置适配，Redis 无对应机制，保持明文传输与修复前行为一致
        redis_id = validated_request_data.get("redis_id")
        return RedisHandler(redis_id).update_or_create(validated_request_data)
