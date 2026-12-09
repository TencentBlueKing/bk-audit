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

import datetime
import os
import time
import traceback
from typing import Any, Dict, List, Optional, Tuple, Type

import requests
from bk_resource import resource
from bk_resource.exceptions import APIRequestError
from blueapps.contrib.celery_tools.periodic import periodic_task
from blueapps.core.celery import celery_app
from blueapps.utils.logger import logger
from celery.schedules import crontab
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from django.utils.translation import gettext

from api.bk_base.constants import StorageType
from api.bk_monitor.constants import BKMONITOR_METRIC_MAX_BATCH_SIZE
from api.bk_monitor.serializers import (
    REPORT_REQUEST_TIMEOUT_MAX,
    REPORT_REQUEST_TIMEOUT_MIN,
)
from apps.exceptions import CoreException
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig, ResourceType, System
from apps.notice.handlers import ErrorMsgHandler
from apps.permission.handlers.resource_types import ResourceEnum, ResourceTypeMeta
from core.lock import lock
from core.monitor import Metric
from services.web.bkbase import clean as bkbase_clean
from services.web.bkbase import plugin_storage_switch
from services.web.bkbase import query as bkbase_query
from services.web.bkbase import snapshot_clean_provision, snapshot_restore
from services.web.bkbase import source as bkbase_source
from services.web.bkbase.common import get_bkbase_version
from services.web.bkbase.constants import BKBaseVersion
from services.web.common.monitor import (
    AssetSyncAnomalyEvent,
    AssetSyncCheckAnomalyEvent,
    LogCollectFlowMetric,
)
from services.web.databus.collector.check.handlers import ReportCheckHandler
from services.web.databus.collector.check.log_flow_sampler import (
    SAMPLE_CUSTOM_TYPES,
    STORAGE_TYPES,
    sample_source,
    sample_storage,
)
from services.web.databus.collector.etl.base import EtlClean
from services.web.databus.collector.handlers import TailLogHandler
from services.web.databus.collector.snapshot.join.base import (
    AssetHandler,
    BasicJoinHandler,
)
from services.web.databus.collector.snapshot.join.http_pull import HttpPullHandler
from services.web.databus.collector_plugin.handlers import (
    EventCollectorEtlHandler,
    PluginEtlHandler,
)
from services.web.databus.constants import (
    API_PUSH_ETL_RETRY_TIMES,
    API_PUSH_ETL_RETRY_WAIT_TIME,
    ASSET_RISK_BKBASE_RT_ID_KEY,
    ASSET_STRATEGY_BKBASE_RT_ID_KEY,
    ASSET_STRATEGY_TAG_BKBASE_RT_ID_KEY,
    ASSET_SYNC_CHECK_STAT_MAX_AGE,
    ASSET_SYNC_STATUS_MSG_ALERT_MAX_LENGTH,
    ASSET_TICKET_NODE_BKBASE_RT_ID_KEY,
    ASSET_TICKET_PERMISSION_BKBASE_RT_ID_KEY,
    CHECK_FAILED_STORAGE_ALL,
    CHECK_METRIC_NONE,
    COLLECTOR_PLUGIN_ID,
    PULL_HANDLER_PRE_CHECK_TIMEOUT,
    AssetSyncAnomalyReason,
    CheckErrorReason,
    CheckErrorType,
    EtlConfigEnum,
    JoinDataType,
    PluginSceneChoices,
    SnapshotRunningStatus,
    SourcePlatformChoices,
)
from services.web.databus.models import (
    CollectorConfig,
    CollectorPlugin,
    Snapshot,
    SnapshotCheckStatistic,
)


@periodic_task(run_every=crontab(minute="*/1"), time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:start_snapshot")
def start_snapshot():
    # 获取所有的启动中快照并逐个运行 (Redis)
    snapshots = Snapshot.objects.filter(
        status__in=(SnapshotRunningStatus.PREPARING.value,),
    )
    is_v4 = get_bkbase_version() == BKBaseVersion.V4
    for snapshot in snapshots:
        binding = snapshot.bkbase_v4_resources or {}
        if is_v4 and not isinstance(binding, dict):
            bkbase_source.fail_snapshot_replay(
                snapshot, operation_id=None, message="Invalid Snapshot resource bindings"
            )
            continue
        binding = binding if isinstance(binding, dict) else {}
        operation = binding.get("source_replay")
        operation = operation if isinstance(operation, dict) else {}
        logger.info(
            "[start_snapshot] SystemID => %s; ResourceTypeID => %s", snapshot.system_id, snapshot.resource_type_id
        )

        try:
            resource_type = ResourceType.objects.get(
                system_id=snapshot.system_id, resource_type_id=snapshot.resource_type_id
            )
        except ResourceType.DoesNotExist:
            if is_v4:
                bkbase_source.fail_snapshot_replay(
                    snapshot,
                    operation_id=operation.get("operation_id"),
                    message="Snapshot resource type no longer exists; the pending operation was cancelled",
                )
            logger.error(
                "[start_snapshot] System %s ResourceType Not Found => %s", snapshot.system_id, snapshot.resource_type_id
            )
            continue

        if is_v4:
            operation_id = operation.get("operation_id")
            active = operation.get("active") and isinstance(operation_id, str) and operation_id
            if operation.get("mode") == snapshot_restore.RESTORE_MODE and active:
                try:
                    handler = HttpPullHandler(
                        System.objects.get(system_id=snapshot.system_id),
                        resource_type,
                        snapshot,
                        snapshot.join_data_type,
                    )
                    handler.pull_type = operation.get("target_pull_type", snapshot.pull_type)
                    snapshot_restore.advance(snapshot, handler.config)
                except (
                    CoreException,
                    APIRequestError,
                    ValueError,
                    TypeError,
                    AttributeError,
                    ImproperlyConfigured,
                    System.DoesNotExist,
                ):
                    bkbase_source.fail_snapshot_replay(
                        snapshot,
                        operation_id=operation.get("operation_id"),
                        message="Snapshot restore configuration is unavailable",
                    )
                    logger.warning("[SnapshotRestore] Cannot advance snapshot %s", snapshot.pk)
                continue
            # 只有明确源维护意图可进入；其他V4快照不能继续旧清洗/入库循环。
            provision = binding.get("source_provision") or {}
            provision = provision if isinstance(provision, dict) else {}
            if (provision or not snapshot.bkbase_data_id) and not active:
                provision_params = None
                try:
                    handler = HttpPullHandler(
                        System.objects.get(system_id=snapshot.system_id),
                        resource_type,
                        snapshot,
                        snapshot.join_data_type,
                    )
                    if not provision:
                        handler.update_or_create()
                    provision_params = handler.config
                    if provision.get("stage") in ("ready", "clean_ready"):
                        snapshot_clean_provision.advance(snapshot, provision_params)
                    else:
                        bkbase_source.advance_source_provision(snapshot, provision_params)
                except (
                    CoreException,
                    APIRequestError,
                    ValueError,
                    TypeError,
                    ImproperlyConfigured,
                    System.DoesNotExist,
                ) as error:
                    operation = (
                        (snapshot.bkbase_v4_resources or {}).get("source_provision")
                        if isinstance(snapshot.bkbase_v4_resources, dict)
                        else None
                    )
                    operation = operation if isinstance(operation, dict) else {}
                    bkbase_source.fail_source_provision(
                        snapshot,
                        operation.get("operation_id"),
                        operation.get("stage"),
                        operation.get("digest"),
                        provision_params,
                        blocker=getattr(error, "blocker_id", None),
                    )
                    logger.warning("[SnapshotProvision] Cannot advance snapshot %s", snapshot.pk)
                continue
            if active:
                try:
                    handler = HttpPullHandler(
                        System.objects.get(system_id=snapshot.system_id),
                        resource_type,
                        snapshot,
                        snapshot.join_data_type,
                    )
                    handler.pull_type = operation.get("target_pull_type", snapshot.pull_type)
                    handler.advance_replay()
                except (
                    CoreException,
                    APIRequestError,
                    ValueError,
                    TypeError,
                    ImproperlyConfigured,
                    System.DoesNotExist,
                ):
                    bkbase_source.fail_snapshot_replay(
                        snapshot,
                        operation_id=operation_id,
                        message="Replay source configuration is unavailable; this operation was cancelled",
                    )
                    logger.warning("[SnapshotReplay] Cannot advance snapshot %s", snapshot.pk)
            else:
                bkbase_source.fail_snapshot_replay(
                    snapshot,
                    operation_id=None,
                    message=gettext("当前 BKBase V4 快照入口尚未适配，仅支持已有资产或基础快照的源维护"),
                )
            continue

        storage_types = snapshot.storages.values_list('storage_type', flat=True)

        for storage_type in storage_types:
            logger.info(f"[start_snapshot] Handling storage_type => {storage_type}")

            ret = None
            if snapshot.join_data_type == "basic":
                ret = BasicJoinHandler(snapshot.system_id, snapshot.resource_type_id, storage_type).start(
                    multiple_storage=True
                )
            elif snapshot.join_data_type == "asset":
                ret = AssetHandler(snapshot.system_id, snapshot.resource_type_id, storage_type).start(
                    multiple_storage=True
                )
            else:
                logger.warning(f"[start_snapshot] Unknown join_data_type: {snapshot.join_data_type}")
            if not ret:
                break
        else:
            # 这里同步下状态，避免状态被其他任务修改
            snapshot.refresh_from_db()
            snapshot.status = SnapshotRunningStatus.RUNNING.value
            snapshot.status_msg = ""
            snapshot.save(update_fields=["status", "status_msg"])


@periodic_task(run_every=crontab(minute="*/10"), time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:sync_tail_log_time")
def sync_tail_log_time():
    collectors = CollectorConfig.objects.all()
    for collector in collectors:
        TailLogHandler.get_instance(collector).sync()


@periodic_task(run_every=crontab(minute="*/1"), time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:change_storage_cluster")
def change_storage_cluster():
    def update_plugin(collector_plugin):
        default_plugin_id = GlobalMetaConfig.get(
            COLLECTOR_PLUGIN_ID,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=collector_plugin.namespace,
        )
        return resource.databus.collector_plugin.update_plugin(
            namespace=collector_plugin.namespace,
            etl_config=collector_plugin.etl_config,
            etl_params=collector_plugin.etl_params,
            is_default=str(default_plugin_id) == str(collector_plugin.collector_plugin_id),
            collector_plugin_id=collector_plugin.collector_plugin_id,
        )

    def change_plugin_storage():
        collector_plugins = CollectorPlugin.objects.filter(storage_changed=True)
        for collector_plugin in collector_plugins:
            try:
                if get_bkbase_version() == BKBaseVersion.V4:
                    if (collector_plugin.bkbase_v4_resources or {}).get(plugin_storage_switch.SWITCH_KEY):
                        plugin_storage_switch.advance(collector_plugin, update_plugin)
                    else:
                        plugin_storage_switch.advance_config_update(collector_plugin, update_plugin)
                    continue
                update_plugin(collector_plugin)
                collector_plugin.refresh_from_db()
                collector_plugin.storage_changed = False
                collector_plugin.save()
            except Exception as err:  # NOCC:broad-except(需要处理所有错误)
                title = gettext("ChangePluginStorageFailed")
                content = gettext("Error: %s") % str(err)
                ErrorMsgHandler(title, content).send()
                logger.exception(
                    "[Change Plugin Storage Failed] CollectorPluginID => %s; Err => %s",
                    collector_plugin.collector_plugin_id,
                    err,
                )

    def change_config_storage():
        collectors = CollectorConfig.objects.filter(storage_changed=True, is_deleted=False)
        for collector in collectors:
            try:
                system = System.objects.get(system_id=collector.system_id)
                etl_storage: EtlClean = EtlClean.get_instance(collector.etl_config)
                etl_storage.update_or_create(
                    collector.collector_config_id,
                    collector.etl_params,
                    collector.fields,
                    system.namespace,
                )
                collector.refresh_from_db()
                collector.storage_changed = False
                collector.save(update_fields=["storage_changed"])
            except Exception as err:  # NOCC:broad-except(需要处理所有错误)
                title = gettext("ChangeCollectorStorageFailed")
                content = gettext("Error: %s") % str(err)
                ErrorMsgHandler(title, content).send()
                logger.exception("[Change Collector Storage Failed] CollectorID => %s; Err => %s", collector.id, err)

    change_plugin_storage()
    change_config_storage()


@periodic_task(run_every=crontab(minute="0", hour="0"), time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:refresh_snapshot")
def refresh_snapshot():
    # 获取所有的运行中快照
    snapshots = Snapshot.objects.filter(status=SnapshotRunningStatus.RUNNING.value).order_by("updated_at")
    if get_bkbase_version() == BKBaseVersion.V4:
        snapshots = snapshots.filter(join_data_type__in=(JoinDataType.ASSET, JoinDataType.BASIC))
    snapshots_count = snapshots.count()
    logger.info(f"[Refresh Snapshot] Snapshots Count => {snapshots_count}")
    if not snapshots_count:
        return
    # 计算需要更新的数量
    ex_days = int(settings.HTTP_PULL_REDIS_TIMEOUT.replace("d", ""))
    past_days = (timezone.now() - snapshots.first().updated_at).days
    updated_count = int(snapshots_count * (past_days / ex_days))
    logger.info(f"[Refresh Snapshot] ex_days => {ex_days}; past_days => {past_days}; updated_count => {updated_count}")
    if not updated_count:
        return
    # 更新状态
    if get_bkbase_version() == BKBaseVersion.V4:
        for snapshot in snapshots[:updated_count]:
            try:
                HttpPullHandler(
                    System.objects.get(system_id=snapshot.system_id),
                    ResourceType.objects.get(system_id=snapshot.system_id, resource_type_id=snapshot.resource_type_id),
                    snapshot,
                    snapshot.join_data_type,
                ).prepare_replay()
            except (
                CoreException,
                APIRequestError,
                ValueError,
                TypeError,
                System.DoesNotExist,
                ResourceType.DoesNotExist,
            ):
                logger.warning("[SnapshotReplay] Preconditions rejected snapshot %s", snapshot.pk)
        return
    snapshot_ids = [snapshot.id for snapshot in snapshots[:updated_count]]
    Snapshot.objects.filter(id__in=snapshot_ids).update(status=SnapshotRunningStatus.PREPARING.value)


@celery_app.task(time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
def create_api_push_etl(collector_config_id: int):
    """
    创建 API PUSH 对应的数据清洗入库链路
    """

    logger.info("[create_api_push_etl] Start %s", datetime.datetime.now())

    collector = CollectorConfig.objects.get(collector_config_id=collector_config_id)
    namespace = CollectorPlugin.objects.get(collector_plugin_id=collector.collector_plugin_id).namespace

    # 创建清洗策略
    fields = [
        {
            **_field,
            "option": {
                "key": f"attributes/{_field['field_name']}",
                "path": f"attributes/{_field['field_name']}",
                "val": None,
            },
        }
        for _field in resource.meta.get_standard_fields()
    ]
    etl_params = {
        "namespace": namespace,
        "collector_config_id": collector.collector_config_id,
        "etl_config": EtlConfigEnum.BK_LOG_JSON.value,
        "etl_params": {"retain_original_text": True},
        "fields": fields,
        "ignore_check": True,
    }

    # Delay 任务不会及时到 BkBase，需要增加 Retry
    retry = 1
    time.sleep(API_PUSH_ETL_RETRY_WAIT_TIME)
    while retry <= API_PUSH_ETL_RETRY_TIMES:
        retry += 1
        try:
            resource.databus.collector.collector_etl(**etl_params)
            retry = API_PUSH_ETL_RETRY_TIMES + 1
            logger.info("[CreateApiPushEtlSuccess] Retry => %s; Collector => %s", retry, collector.collector_config_id)
        except Exception as err:  # NOCC:broad-except(需要处理所有错误)
            logger.exception(
                "[CreateApiPushEtlError] Retry => %s; Error => %s; Detail %s;", retry, str(err), traceback.format_exc()
            )
            if isinstance(err, APIRequestError):
                time.sleep(API_PUSH_ETL_RETRY_WAIT_TIME)
            else:
                break

    logger.info("[create_api_push_etl] End %s", datetime.datetime.now())


@lock(lock_name="celery:check_report_continues")
def check_report_continues(end_time: datetime.datetime = None, time_period: int = None, time_range: int = None):
    """检查上报数据是否连续"""

    if not os.getenv("BKAPP_COLLECTOR_CHECK_REPORT_ACCESS_TOKEN"):
        return

    namespaces = CollectorPlugin.objects.all().order_by().values_list("namespace", flat=True).distinct()

    for namespace in namespaces:
        try:
            ReportCheckHandler(
                namespace=namespace, end_time=end_time, time_period=time_period, time_range=time_range
            ).check()
        except Exception as err:  # NOCC:broad-except(需要处理所有错误)
            logger.error(
                "[ReportCheckRunFailed] "
                "Namespace => %s; "
                "end_time => %s; "
                "time_period => %s; "
                "time_range => %s; "
                "Err => %s",
                namespace,
                end_time,
                time_period,
                time_range,
                err,
            )


@periodic_task(run_every=crontab(minute="*/1"), time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:create_or_update_plugin_etl")
def create_or_update_plugin_etl(collector_plugin_id: int = None, *, retry_failed: bool | None = None):
    """推进插件清洗入库。按 ID 时，缺省续原流程，True 显式恢复，False 应用新配置。"""

    if collector_plugin_id:
        plugins = CollectorPlugin.objects.filter(collector_plugin_id=collector_plugin_id)
    else:
        # 仅为日志/事件采集插件创建入库
        plugins = bkbase_clean.pending_plugins(
            CollectorPlugin.objects.filter(
                plugin_scene__in=[PluginSceneChoices.EVENT.value, PluginSceneChoices.COLLECTOR.value],
            )
        )
    # 创建或更新
    handler_map = {
        PluginSceneChoices.EVENT.value: EventCollectorEtlHandler,
        PluginSceneChoices.COLLECTOR.value: PluginEtlHandler,
    }
    for plugin in plugins:
        handler = handler_map.get(plugin.plugin_scene)
        if not handler:
            logger.error("[PluginEtlHandlerNotFound] PluginScene => %s", plugin.plugin_scene)
            continue
        try:
            if collector_plugin_id:
                bkbase_clean.reset_plugin_operation(plugin, retry_failed=retry_failed)
            handler(collector_plugin_id=plugin.collector_plugin_id).create_or_update()
        except bkbase_clean.PLUGIN_OPERATION_EXCEPTIONS as error:
            if bkbase_clean.get_bkbase_version() != bkbase_clean.BKBaseVersion.V4:
                raise
            logger.exception("BKBase V4 plugin task failed: %s", plugin.pk)
            bkbase_clean.record_plugin_failure(plugin, error)


def _check_error_reason(err: Exception) -> str:
    """把校验任务捕获到的异常收敛成固定的失败原因，作为监控指标的维度。"""

    if isinstance(err, requests.exceptions.Timeout):
        return CheckErrorReason.TIMEOUT.value
    if isinstance(err, requests.exceptions.ConnectionError):
        return CheckErrorReason.CONNECTION_ERROR.value
    if isinstance(err, (requests.exceptions.HTTPError, APIRequestError)):
        return CheckErrorReason.QUERY_FAILED.value
    return CheckErrorReason.UNKNOWN.value


def _query_storage_count(count_sql: str, storage_type: str) -> Tuple[Optional[int], Optional[Exception]]:
    """对单种存储执行 count(*)，返回 (数量, 异常)；查询失败时数量为 None。"""

    try:
        resp = bkbase_query.query_sync(count_sql, prefer_storage=storage_type)
        return (resp or {}).get("list", [{}])[0].get("count", 0), None
    except Exception as e:  # NOCC:broad-except(需要处理所有错误)
        logger.exception("[JoinDataCheckFailed] Error while querying storage(%s): %s", storage_type, e)
        return None, e


@periodic_task(run_every=crontab(minute="0", hour="5"), time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:check_join_data")
def check_join_data():
    # 获取所有状态为 'running' 的快照记录
    snapshots = Snapshot.objects.filter(status=SnapshotRunningStatus.RUNNING)

    # 遍历每个快照记录并执行检查
    for snapshot in snapshots:
        system_id = snapshot.system_id
        resource_type_id = snapshot.resource_type_id
        join_data_type = snapshot.join_data_type

        # 获取系统和资源类型信息
        try:
            system = System.objects.get(system_id=system_id)
        except System.DoesNotExist:
            # 只跳过这一个资产。整个任务若在这里中断，排在后面的资产会沿用前一天的统计被上报
            logger.error("[JoinDataCheckFailed] System Not Found => %s/%s", system_id, resource_type_id)
            continue
        try:
            resource_type = ResourceType.objects.get(system_id=system_id, resource_type_id=resource_type_id)
        except ResourceType.DoesNotExist:
            logger.error("[JoinDataCheckFailed] System %s ResourceType Not Found => %s", system_id, resource_type_id)
            continue

        # 构建请求体
        body = {
            "type": resource_type_id,
            "method": "fetch_instance_list",
            "filter": {"start_time": 0, "end_time": int(datetime.datetime.now().timestamp()) * 1000},
            "page": {"offset": 0, "limit": 1},
        }

        error_type = None
        error_reason = None
        try:
            # 设置 HttpPullHandler
            pull_handler = HttpPullHandler(system, resource_type, Snapshot(), join_data_type)
            # 执行 HTTP 请求
            web = requests.session()
            resp = web.post(
                pull_handler.url,
                json=body,
                headers={"Authorization": pull_handler.authorization},
                timeout=PULL_HANDLER_PRE_CHECK_TIMEOUT,
            )
            resp.raise_for_status()  # 检查请求是否成功
            content = resp.json()
            result = content.get("result", True)
            http_pull_count = (content.get("data") or {}).get("count")
            if not isinstance(http_pull_count, int):
                # 返回成功却没有带数量时，不能记成“源端数量为 0”：那样该资产的差异率是 0，真实缺口会被掩盖
                http_pull_count = 0
                result = False
            if not result:
                error_type = CheckErrorType.SOURCE.value
                error_reason = CheckErrorReason.QUERY_FAILED.value
        except Exception as e:  # NOCC:broad-except(需要处理所有错误)
            # 如果发生异常，将 storage_count 设置为 0，并且 result 设置为 False
            logger.exception("[JoinDataCheckFailed] Error while querying source: %s", e)
            http_pull_count = 0
            result = False
            error_type = CheckErrorType.SOURCE.value
            error_reason = _check_error_reason(e)
        # 请求存储中的数据总数
        count_sql = f"select count(*) as count from {snapshot.bkbase_table_id} limit 1"
        # Doris 和 HDFS 分开查询：一边失败不影响另一边，并能记录是哪种存储失败
        doris_storage_count, doris_error = _query_storage_count(count_sql, StorageType.DORIS.value)
        hdfs_storage_count, hdfs_error = _query_storage_count(count_sql, StorageType.HDFS.value)

        failed_storage = None
        if doris_error is not None and hdfs_error is not None:
            failed_storage = CHECK_FAILED_STORAGE_ALL
        elif doris_error is not None:
            failed_storage = StorageType.DORIS.value
        elif hdfs_error is not None:
            failed_storage = StorageType.HDFS.value

        if failed_storage is not None:
            # 查询失败的存储数量记 0，成功的另一边如实保留；任一存储失败，整次检查即视为失败
            doris_storage_count = doris_storage_count or 0
            hdfs_storage_count = hdfs_storage_count or 0
            result = False
            # 仅当源端未失败时才标记为存储失败，避免覆盖先发生的源端故障
            if not error_type:
                error_type = CheckErrorType.STORAGE.value
                error_reason = _check_error_reason(doris_error or hdfs_error)

        # 将结果保存到 JoinDataCheckStatistic 表
        SnapshotCheckStatistic.objects.update_or_create(
            system_id=system_id,
            resource_type_id=resource_type_id,
            join_data_type=join_data_type,
            defaults={
                "http_pull_count": http_pull_count,
                "doris_storage_count": doris_storage_count,
                "hdfs_storage_count": hdfs_storage_count,
                "result": result,
                "error_type": error_type,
                "error_reason": error_reason,
                "failed_storage": failed_storage,
                "checked_at": timezone.now(),
            },
        )


@celery_app.task(soft_time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(load_lock_name=lambda system_id: f"restart_resource_snapshots:{system_id}")
def refresh_system_snapshots(system_id: int):
    """
    刷新当前系统下运行中的资源快照
    """

    logger.info("[restart_resource_types] system_id %s Start", system_id)

    system = System.objects.filter(system_id=system_id).first()
    if not system:
        logger.info("[restart_resource_types] system_id %s Not Found", system_id)
        return

    # 仅修改当前系统下存在的资源类型的快照
    resource_type_ids = ResourceType.objects.filter(system_id=system_id).values_list("resource_type_id", flat=True)

    if get_bkbase_version() == BKBaseVersion.V4:
        # 独立源维护不进入旧Clean/Storage组合启动流程，也不覆盖正在进行的操作。
        snapshots = Snapshot.objects.filter(
            system_id=system_id,
            resource_type_id__in=resource_type_ids,
            status=SnapshotRunningStatus.RUNNING.value,
            join_data_type__in=(JoinDataType.ASSET, JoinDataType.BASIC),
        )
        for snapshot in snapshots:
            baseline = None
            try:
                resource_type = ResourceType.objects.get(
                    system_id=system_id, resource_type_id=snapshot.resource_type_id
                )
                baseline = bkbase_source.configuration_request_digest(snapshot)
                HttpPullHandler(system, resource_type, snapshot, snapshot.join_data_type).update_or_create()
            except (
                CoreException,
                APIRequestError,
                ValueError,
                TypeError,
                System.DoesNotExist,
                ResourceType.DoesNotExist,
            ) as error:
                bkbase_source.record_configuration_rejection(snapshot, baseline, error)
                logger.warning("[SnapshotConfiguration] Preconditions rejected snapshot %s", snapshot.pk)
        return

    updated_count = Snapshot.objects.filter(
        system_id=system_id,
        resource_type_id__in=resource_type_ids,
        status=SnapshotRunningStatus.RUNNING.value,
    ).update(status=SnapshotRunningStatus.PREPARING.value)

    logger.info("[restart_resource_types] system_id %s Updated %s", system_id, updated_count)


@periodic_task(run_every=crontab(minute="0", hour="*"), soft_time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:sync_asset_bkbase_rt_ids")
def sync_asset_bkbase_rt_ids():
    """
    同步资产快照的 bkbase_table_id 到全局配置
    """

    asset_configs: Dict[Type[ResourceTypeMeta], str] = {
        ResourceEnum.RISK: ASSET_RISK_BKBASE_RT_ID_KEY,
        ResourceEnum.STRATEGY: ASSET_STRATEGY_BKBASE_RT_ID_KEY,
        ResourceEnum.STRATEGY_TAG: ASSET_STRATEGY_TAG_BKBASE_RT_ID_KEY,
        ResourceEnum.TICKET_PERMISSION: ASSET_TICKET_PERMISSION_BKBASE_RT_ID_KEY,
        ResourceEnum.TICKET_NODE: ASSET_TICKET_NODE_BKBASE_RT_ID_KEY,
    }

    # TODO: 当前只有一个 namespace，直接使用 settings.DEFAULT_NAMESPACE，后续需要支持多 namespace
    for resource_cls, config_key in asset_configs.items():
        result_table_id = GlobalMetaConfig.get(
            config_key,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=settings.DEFAULT_NAMESPACE,
            default="",
        )
        if result_table_id:
            logger.info(
                "[sync_asset_bkbase_rt_ids] config_key:%s already exists, result_table_id:%s",
                config_key,
                result_table_id,
            )
            continue

        snapshot: Optional[Snapshot] = (
            Snapshot.objects.filter(
                system_id=resource_cls.system_id,
                resource_type_id=resource_cls.id,
                status=SnapshotRunningStatus.RUNNING.value,
                bkbase_data_id__isnull=False,
                join_data_type=JoinDataType.ASSET.value,
            )
            .order_by("-updated_at")
            .first()
        )
        if not snapshot or not snapshot.bkbase_table_id:
            logger.info("[sync_asset_bkbase_rt_ids] config_key:%s, snapshot not found", config_key)
            continue

        logger.info(
            "[sync_asset_bkbase_rt_ids] config_key:%s, snapshot found, result_table_id:%s",
            config_key,
            snapshot.bkbase_table_id,
        )
        GlobalMetaConfig.set(
            config_key,
            str(snapshot.bkbase_table_id),
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=settings.DEFAULT_NAMESPACE,
        )


# =============================================================================
# 资产可观测性上报
#
# 一、指标监控（仪表盘 + 阈值告警）
#
#   1. sync_health（资产同步健康度，每15min上报）
#      - 含义：0=健康，1=异常(FAILED 或 卡在启动中超时)
#      - 仪表盘：
#        a) 整体健康率折线图
#           横轴：时间(15min粒度)；纵轴：健康率% = (1 - avg(sync_health)) * 100%
#           → 看整体资产同步健康趋势
#        b) 异常资产明细表
#           数据：查询 sync_health=1 的记录，每行 target = {system_id}_{resource_type_id}
#           含义：当前查询窗口内处于异常状态的资产清单（资产恢复后下次上报即消失）
#           → 定位具体异常资产
#
#   2. http_pull_count 与 storage_count（源端量 vs 存储量，每日上报）
#      - 含义：http_pull_count = 源端量；storage_count = doris/hdfs存储量
#      - 仪表盘：
#        a) 源端量 vs 存储量对比折线图
#           横轴：时间(日粒度)；纵轴：count
#           双线：http_pull_count 与 storage_count
#
#   3. diff_count / diff_rate（资产数据量差异，每日上报）
#      - 含义：diff_count = 源端量 - 存储量(收敛≥0)；diff_rate = diff_count/源端量
#      - 仪表盘：
#        a) diff_rate 趋势折线图
#           横轴：时间(日粒度)；纵轴：diff_rate%
#           分组：按 storage_type(doris/hdfs) 分多条线
#           → 观察数据丢失率的变化趋势
#      - 告警策略：
#        · 策略：diff_rate > 10% (可调整)
#
# 二、事件告警（实时通知）
#
#   1. asset_sync_status_anomaly（状态类异常，15min 级）
#      - reason=status_failed：同步链路失败，需立即排查
#      - reason=preparing_timeout：卡在启动中超 6h，需检查 BkBase 任务
#      - 注：事件已做去重(cache.add)，持续异常在窗口内只报一次
#
#   2. asset_sync_data_anomaly（数据类异常，日级）
#      - reason=source_pull_failed：源系统拉取失败，检查 callback_url
#      - reason=storage_query_failed：存储查询失败，检查 Doris/HDFS
#
# =============================================================================


def _detect_status_anomaly(snap: Snapshot) -> Optional[str]:
    """判定单个资产快照的状态类异常原因，无异常返回 None。

    FAILED 直接视为异常；
    PREPARING 且超过 ASSET_SYNC_PREPARING_TIMEOUT 视为「卡在启动中超时」异常。
    """
    if snap.status == SnapshotRunningStatus.FAILED.value:
        return AssetSyncAnomalyReason.STATUS_FAILED.value
    if (
        snap.status == SnapshotRunningStatus.PREPARING.value
        and snap.updated_at
        and (timezone.now() - snap.updated_at).total_seconds() > settings.ASSET_SYNC_PREPARING_TIMEOUT
    ):
        return AssetSyncAnomalyReason.PREPARING_TIMEOUT.value
    return None


@periodic_task(run_every=crontab(minute="*/15"), time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:report_asset_sync_status")
def report_asset_sync_status():
    """
    资产同步「状态」上报
    上报 sync_health 指标 + 状态类事件（STATUS_FAILED / PREPARING_TIMEOUT ）
    """
    metric_records = []
    snapshots = list(
        Snapshot.objects.exclude(status=SnapshotRunningStatus.CLOSED.value).filter(
            join_data_type=JoinDataType.ASSET.value
        )
    )
    for snap in snapshots:
        # 不健康口径与状态类事件保持一致：FAILED 或 卡在启动中超时
        sync_health = 1 if _detect_status_anomaly(snap) else 0
        metric_records.append(
            {
                "target": f"{snap.system_id}_{snap.resource_type_id}",
                "metrics": {"sync_health": sync_health},
                "dimension": {
                    "system_id": snap.system_id,
                    "resource_type_id": snap.resource_type_id,
                    "join_data_type": snap.join_data_type,
                    "status": snap.status,
                },
            }
        )

    if not metric_records:
        logger.info("[AssetSyncReport] no status records to report")
        return

    # 使用 Metric 封装类上报
    metric = Metric(records=metric_records)
    if not metric.is_configured:
        logger.warning("[AssetSyncReport] status metric skipped, metric data_id unset")
    else:
        metric.report()
        logger.info("[AssetSyncReport] status metric reported: %s records", len(metric_records))

    # ---------- 事件 ----------
    for snap in snapshots:
        try:
            # 判定状态类异常（与 sync_health 指标共用同一口径）
            reason = _detect_status_anomaly(snap)
            if not reason:
                continue
            # 去重：持续异常在,同一 (资产, reason) 在窗口内只报一次
            dedup_ttl = settings.DEFAULT_CACHE_LOCK_TIMEOUT
            dedup_key = f"asset_sync:alert:{snap.system_id}:{snap.resource_type_id}:{reason}"
            if not cache.add(dedup_key, "1", dedup_ttl):
                continue
            # 失败原因只拼进告警正文（extra 不进入维度），让看告警的人不用进后台查 status_msg
            status_msg = (snap.status_msg or "")[:ASSET_SYNC_STATUS_MSG_ALERT_MAX_LENGTH]
            AssetSyncAnomalyEvent(
                target=f"{snap.system_id}_{snap.resource_type_id}",
                context={
                    "system_id": snap.system_id,
                    "resource_type_id": snap.resource_type_id,
                    "join_data_type": snap.join_data_type,
                    "reason": reason,
                },
                extra={"status_msg": status_msg} if status_msg else None,
            ).report()
        except Exception as err:
            logger.exception(
                "[AssetSyncReport] status anomaly %s/%s err=%s", snap.system_id, snap.resource_type_id, err
            )
    logger.info("[AssetSyncReport] status anomaly events reported")


def _is_current_round_stat(stat: SnapshotCheckStatistic) -> bool:
    """统计是否由最近一轮校验写入。校验任务中断或资产被跳过时留下的旧统计，不能当作当天结果上报。"""

    return stat.checked_at is not None and timezone.now() - stat.checked_at <= datetime.timedelta(
        seconds=ASSET_SYNC_CHECK_STAT_MAX_AGE
    )


@periodic_task(run_every=crontab(minute="0", hour="6"), time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:report_asset_sync_count")
def report_asset_sync_count():
    """
    资产同步「数量差异」上报(复用check_join_data结果）
    上报数量差异指标 + 检查结果指标 + 数据类事件（SOURCE_PULL_FAILED / STORAGE_QUERY_FAILED）
    """
    # 仅上报未关闭的「资产(asset)」快照
    active_keys = set(
        Snapshot.objects.filter(
            status=SnapshotRunningStatus.RUNNING.value, join_data_type=JoinDataType.ASSET.value
        ).values_list("system_id", "resource_type_id")
    )
    metric_records = []
    # 检查结果指标：成功和失败都报，监控侧可按资产统计失败次数、失败原因和失败的存储
    check_records = []
    # 只采用最近一轮校验写入的统计：检查结果指标、差异率指标和检查失败事件都以它为准
    all_stats = list(SnapshotCheckStatistic.objects.all())
    stats = [stat for stat in all_stats if _is_current_round_stat(stat)]
    if len(stats) != len(all_stats):
        logger.info("[AssetSyncReport] stale check statistics skipped: %s records", len(all_stats) - len(stats))
    for stat in stats:
        if stat.join_data_type != JoinDataType.ASSET.value:
            continue
        if (stat.system_id, stat.resource_type_id) not in active_keys:
            continue
        check_records.append(
            {
                "target": f"{stat.system_id}_{stat.resource_type_id}",
                "metrics": {
                    "asset_sync_check_failed": 0 if stat.result else 1,
                    "http_pull_count": stat.http_pull_count,
                },
                "dimension": {
                    "system_id": stat.system_id,
                    "resource_type_id": stat.resource_type_id,
                    "join_data_type": stat.join_data_type,
                    "error_type": stat.error_type or CHECK_METRIC_NONE,
                    "error_reason": stat.error_reason or CHECK_METRIC_NONE,
                    "failed_storage": stat.failed_storage or CHECK_METRIC_NONE,
                },
            }
        )
        # 检查失败不是数据丢失：失败的资产只走异常事件，不进入差异率
        if not stat.result:
            continue
        for storage_type, storage_count in (
            (StorageType.DORIS.value, stat.doris_storage_count),
            (StorageType.HDFS.value, stat.hdfs_storage_count),
        ):
            # 差异 = 源端量 - 存储量；存储量大于源端量（增量拉取、历史残留等）时差异为负，统一收敛为 0，避免仪表盘阈值告警因负值漏报。
            diff_count = max(0, stat.http_pull_count - storage_count)
            diff_rate = (diff_count / stat.http_pull_count) if stat.http_pull_count > 0 else 0
            metric_records.append(
                {
                    "target": f"{stat.system_id}_{stat.resource_type_id}",
                    "metrics": {
                        "http_pull_count": stat.http_pull_count,
                        "storage_count": storage_count,
                        "diff_count": diff_count,
                        "diff_rate": round(diff_rate, 4),
                    },
                    "dimension": {
                        "system_id": stat.system_id,
                        "resource_type_id": stat.resource_type_id,
                        "join_data_type": stat.join_data_type,
                        "storage_type": storage_type,
                    },
                }
            )

    if check_records:
        # 检查结果与差异率是不同的指标名，沿用「一类指标一个上报实例」的惯例
        check_metric = Metric(records=check_records)
        if not check_metric.is_configured:
            logger.warning("[AssetSyncReport] check metric skipped, metric data_id unset")
        else:
            check_metric.report()
            logger.info("[AssetSyncReport] check metric reported: %s records", len(check_records))

    if not metric_records:
        # 所有资产都检查失败时差异率记录为空。这里不能直接返回：下方的检查失败事件仍要上报
        logger.info("[AssetSyncReport] no metric records to report")
    else:
        metric = Metric(records=metric_records)
        if not metric.is_configured:
            logger.warning("[AssetSyncReport] count metric skipped, metric data_id unset")
        else:
            metric.report()
            logger.info("[AssetSyncReport] count metric reported: %s records", len(metric_records))

    # ---------- 事件 ---------
    stat_map = {(s.system_id, s.resource_type_id, s.join_data_type): s for s in stats}
    # 仅针对 RUNNING 且存在检查记录的资产：result=False 才视为数据异常
    for snap in Snapshot.objects.filter(
        status=SnapshotRunningStatus.RUNNING.value, join_data_type=JoinDataType.ASSET.value
    ):
        try:
            stat = stat_map.get((snap.system_id, snap.resource_type_id, snap.join_data_type))
            if stat is None or stat.result:
                continue
            # 区分源系统拉取失败 / 存储查询失败
            if stat.error_type == CheckErrorType.SOURCE.value:
                reason = AssetSyncAnomalyReason.SOURCE_PULL_FAILED.value
            elif stat.error_type == CheckErrorType.STORAGE.value:
                reason = AssetSyncAnomalyReason.STORAGE_QUERY_FAILED.value
            else:
                # error_type 为 None 或未知值，跳过事件上报
                logger.warning(
                    "[AssetSyncReport] count anomaly %s/%s has unexpected error_type=%s",
                    snap.system_id,
                    snap.resource_type_id,
                    stat.error_type,
                )
                continue
            AssetSyncCheckAnomalyEvent(
                target=f"{snap.system_id}_{snap.resource_type_id}",
                context={
                    "system_id": snap.system_id,
                    "resource_type_id": snap.resource_type_id,
                    "join_data_type": snap.join_data_type,
                    "reason": reason,
                },
            ).report()
        except Exception as err:
            logger.exception("[AssetSyncReport] count anomaly %s/%s err=%s", snap.system_id, snap.resource_type_id, err)
    logger.info("[AssetSyncReport] count anomaly events reported")


@periodic_task(run_every=crontab(minute="*/1"), time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:poll_bkbase_v4_clean_operations")
def poll_bkbase_v4_clean_operations():
    """V4清洗/删源每次只做一次观测，避免请求线程等待。"""
    bkbase_clean.poll_clean_operations()
    bkbase_source.poll_source_operations()


# =============================================================================
# BK Log -> Doris 水位监控
#
# 口径：只上报指标，不判定断流、不写阈值、不落库、不发事件。
#   - 采样对象：未删除 + 已接入 BK Log + log/otlp_log 日志采集项
#   - 源端记录（每采集项 1 条）：source_query_ok / source_receive_time / source_age_seconds
#   - 存储记录（每采集项 × 每 storage_type 1 条，首轮仅 doris）：
#     storage_query_ok / storage_has_watermark / storage_receive_time /
#     lag_seconds / lag_source_receive_time
#   - 轮次记录（每轮 1 条）：heartbeat / duration_seconds / collector_total / collector_failed /
#     collector_skipped / metric_report_failed（指标未送达批次数，与采样失败分开统计）
#   - 每采集项采样完成后立即分批上报；达到软截止停止继续查询，避免慢查/硬杀丢失已采结果
# 监控平台策略：
#   - lag 大 + age 小 → 源端仍前进、Doris 没跟上
#   - age 大 → BK Log 自身停滞；不再重复判定 Doris 停滞
#   - query_ok=0 / has_watermark=0 → 接口异常 / 缺水位，单独观测
# =============================================================================


def _build_flow_dimension(collector: CollectorConfig, storage_type: Optional[str] = None) -> Dict[str, str]:
    """维度统一转字符串并补空串：Metric 会静默丢弃 None 维度，避免维度集不一致。"""
    dimension = {
        "system_id": collector.system_id or "",
        "collector_config_id": str(collector.collector_config_id),
        "bk_data_id": "" if collector.bk_data_id is None else str(collector.bk_data_id),
    }
    if storage_type:
        dimension["storage_type"] = storage_type
    return dimension


def _build_flow_records(
    collector: CollectorConfig,
    source: Dict[str, Any],
    storage_type: str,
    storage: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """组装单个采集项的单条存储记录（源端记录由调用方单独组装一次）。"""
    dimension = _build_flow_dimension(collector, storage_type)
    metrics: Dict[str, int] = {
        "log_collect_storage_query_ok": storage["query_ok"],
        "log_collect_storage_has_watermark": storage["has_watermark"],
    }
    if storage["receive_time"] is not None:
        metrics["log_collect_storage_receive_time"] = storage["receive_time"]
    # 至少两侧均查询成功且有可用水位才计算延迟；算不出就不报（缺值不补 0）
    if (
        source["query_ok"] == 1
        and storage["query_ok"] == 1
        and source["receive_time"] is not None
        and storage["receive_time"] is not None
    ):
        metrics["log_collect_lag_seconds"] = source["receive_time"] - storage["receive_time"]
        metrics["log_collect_lag_source_receive_time"] = source["receive_time"]
    return [{"target": str(collector.collector_config_id), "metrics": metrics, "dimension": dimension}]


LOG_FLOW_CURSOR_CACHE_KEY = "celery:collector_log_flow_check:cursor"
LOG_FLOW_CURSOR_CACHE_TIMEOUT = 24 * 60 * 60


def _flow_clock() -> float:
    """单独封装时钟，便于在测试中确定性地模拟软截止与慢查硬杀时刻。"""
    return time.time()


def _get_flow_cursor(total: int) -> int:
    """读取本轮起始位置；缓存不可用或值异常时退化为 0，不阻断采样。"""
    if total <= 0:
        return 0
    try:
        cursor = int(cache.get(LOG_FLOW_CURSOR_CACHE_KEY, 0))
    except (TypeError, ValueError):
        return 0
    except Exception:  # NOCC:broad-except(缓存异常不能中断监控任务)
        logger.warning("[CollectorLogFlowCheck] cursor read failed, fallback to 0")
        return 0
    return max(cursor, 0) % total


def _set_flow_cursor(total: int, cursor: int, advanced: int) -> Optional[int]:
    """写入分片游标并返回下一轮起点；advanced >= total 归 0，写入失败返回 None。"""
    if total <= 0:
        return 0
    next_cursor = 0 if advanced >= total else (cursor + advanced) % total
    try:
        cache.set(LOG_FLOW_CURSOR_CACHE_KEY, next_cursor, LOG_FLOW_CURSOR_CACHE_TIMEOUT)
    except Exception:  # NOCC:broad-except(缓存异常不能中断监控任务)
        logger.warning("[CollectorLogFlowCheck] cursor write failed, keep previous position")
        return None
    return next_cursor


def _rotate_collectors(collectors: List[CollectorConfig], cursor: int) -> List[CollectorConfig]:
    """把上一轮未覆盖的采集项旋转到本轮队首，避免软截止造成永久饥饿。"""
    if not cursor or not collectors:
        return list(collectors)
    return collectors[cursor:] + collectors[:cursor]


def _flow_timeout(now: float, deadline: float, cap: float) -> float:
    """按绝对截止时间裁剪单次查询/上报预算；``cap`` 为单次预算上限。"""
    return min(max(float(cap), 0.0), max(deadline - now, 0.0))


def _flow_report_timeout(now: float, deadline: float, cap: float, minimum_timeout: float = 0.0) -> float:
    """裁剪上报预算到 ReportMetricSerializer 接受的范围；预算耗尽返回 0。

    ``minimum_timeout`` 给轮次心跳兜底：即使预算耗尽，仍保留一次最小发送机会。
    """
    floor = 0.0
    if minimum_timeout > 0:
        floor = min(max(float(minimum_timeout), REPORT_REQUEST_TIMEOUT_MIN), REPORT_REQUEST_TIMEOUT_MAX)
    timeout = _flow_timeout(now, deadline, cap)
    if timeout <= 0:
        return floor
    return min(max(float(timeout), REPORT_REQUEST_TIMEOUT_MIN), REPORT_REQUEST_TIMEOUT_MAX)


def _report_flow_metrics(
    records: List[Dict[str, Any]],
    deadline: float,
    cap: float,
    minimum_timeout: float = 0.0,
    now: Optional[float] = None,
) -> Tuple[int, bool]:
    """分块上报并返回 ``(失败批次数, 是否因预算耗尽停止)``。

    ``deadline`` 是绝对截止时间；除调用方传入的 ``now`` 用于首批外，每批发送前
    都重新取时钟计算预算，避免首批耗时后后续批次仍使用同一份过期预算。
    未配置 BKM 指标数据源时跳过且不记为失败。
    """
    metric = LogCollectFlowMetric(records=records)
    if not metric.is_configured:
        logger.warning("[CollectorLogFlowCheck] metric skipped, data_id/access_token unset")
        return 0, False
    ready_records = metric.records
    # 单批不超过 ReportMetric 上限，避免内部分片共用同一份超时预算。
    chunk_size = min(max(settings.LOG_FLOW_METRIC_CHUNK_SIZE, 1), BKMONITOR_METRIC_MAX_BATCH_SIZE)
    failed = 0
    exhausted = False
    for index, start in enumerate(range(0, len(ready_records), chunk_size)):
        batch_now = now if index == 0 and now is not None else _flow_clock()
        timeout = _flow_report_timeout(batch_now, deadline, cap, minimum_timeout)
        if timeout <= 0:
            remaining_batches = (len(ready_records) - start + chunk_size - 1) // chunk_size
            failed += remaining_batches
            exhausted = True
            logger.warning(
                "[CollectorLogFlowCheck] metric report skipped, reason=budget exhausted, batches=%s",
                remaining_batches,
            )
            break
        chunk = ready_records[start : start + chunk_size]
        if Metric(records=chunk).report(request_timeout=timeout) is None:
            failed += 1
            logger.warning("[CollectorLogFlowCheck] metric report failed, records=%s", len(chunk))
    return failed, exhausted


def _flush_flow_records(records: List[Dict[str, Any]], deadline: float, cap: float) -> Tuple[int, bool]:
    """立即上报当前批次并清空，返回 ``(失败批次数, 是否因预算耗尽停止)``。"""
    if not records:
        return 0, False
    # 传入副本，后续 clear 不会影响 Metric 已构建的 records。
    failed, exhausted = _report_flow_metrics(list(records), deadline=deadline, cap=cap)
    records.clear()
    return failed, exhausted


@periodic_task(
    # timedelta 对任意周期都保持等间隔。
    run_every=datetime.timedelta(seconds=settings.LOG_FLOW_PERIOD_MINUTES * 60),
    time_limit=settings.LOG_FLOW_TIME_LIMIT,
)
@lock(lock_name="celery:collector_log_flow_check", timeout=settings.LOG_FLOW_LOCK_TIMEOUT)
def collector_log_flow_check():
    """BK Log -> Doris 水位监控（纯指标上报、分批发送、分片续采）"""
    started_at = _flow_clock()
    # 硬时限内切出：采样窗口、上报预留、心跳窗口。
    time_limit = max(float(settings.LOG_FLOW_TIME_LIMIT), 1.0)
    reserve = min(max(float(settings.LOG_FLOW_REPORT_RESERVE_SECONDS), 0.0), time_limit / 2)
    # 心跳独占窗口，单项查询/上报不得侵入。
    heartbeat_reserve = min(max(float(settings.LOG_FLOW_HEARTBEAT_RESERVE_SECONDS), 1.0), time_limit / 4)
    report_reserve = max(reserve, heartbeat_reserve)
    hard_deadline = started_at + time_limit
    soft_deadline = hard_deadline - report_reserve  # 停止启动新采集项
    item_deadline = hard_deadline - heartbeat_reserve  # 单项查询/上报硬边界
    # SoftDeleteModelManager 自动过滤 is_deleted=False
    collectors = sorted(
        CollectorConfig.objects.filter(
            source_platform=SourcePlatformChoices.BKLOG.value,
            custom_type__in=SAMPLE_CUSTOM_TYPES,
        ),
        key=lambda collector: collector.collector_config_id,
    )
    total = len(collectors)
    # 单轮跑不完时，下一轮从上次未覆盖的位置继续，保证每个采集项最终都产出指标。
    cursor = _get_flow_cursor(total)
    next_cursor = cursor
    ordered = _rotate_collectors(collectors, cursor)

    records: List[Dict[str, Any]] = []
    failed = 0
    processed = 0
    metric_report_failed = 0
    stopped_early = False
    for collector in ordered:
        now = _flow_clock()
        if now >= soft_deadline:
            stopped_early = True
            break
        # 每项操作都按当前剩余时间裁剪预算，避免 60s 默认 TIMEOUT 越过硬时限。
        source_cap = max(float(settings.LOG_FLOW_SOURCE_QUERY_TIMEOUT), 1.0)
        source_timeout = _flow_timeout(now, item_deadline, source_cap)
        if source_timeout <= 0:
            stopped_early = True
            break
        # 先占住游标：硬杀时下一轮仍从后续项继续。
        written = _set_flow_cursor(total, cursor, processed + failed + 1)
        if written is not None:
            next_cursor = written
        try:
            source = sample_source(collector, timeout=source_timeout)
        except Exception:  # NOCC:broad-except(单采集项失败不能中断整轮)
            logger.exception("[CollectorLogFlowCheck] source failed, collector=%s", collector.collector_config_id)
            failed += 1
            continue

        # 源端记录：查询成功但无有效水位时，只保留 query_ok=1，时间/停滞指标留空。
        source_metrics: Dict[str, int] = {"log_collect_source_query_ok": source["query_ok"]}
        if source["receive_time"] is not None:
            source_metrics["log_collect_source_receive_time"] = source["receive_time"]
        if source["age_seconds"] is not None:
            source_metrics["log_collect_source_age_seconds"] = source["age_seconds"]
        records.append(
            {
                "target": str(collector.collector_config_id),
                "metrics": source_metrics,
                "dimension": _build_flow_dimension(collector),
            }
        )

        # 首轮 STORAGE_TYPES 只有 doris；HDFS 查询/容量问题后续排查后再加入。
        for storage_type in STORAGE_TYPES:
            now = _flow_clock()
            storage_timeout = _flow_timeout(now, item_deadline, settings.LOG_FLOW_STORAGE_QUERY_TIMEOUT)
            if storage_timeout <= 0:
                # 预算只够心跳时跳过 Doris 慢查。
                logger.warning(
                    "[CollectorLogFlowCheck] storage skipped, collector=%s, storage=%s, reason=budget exhausted",
                    collector.collector_config_id,
                    storage_type,
                )
                storage = {"query_ok": 0, "has_watermark": 0, "receive_time": None}
            else:
                try:
                    storage = sample_storage(collector, storage_type, timeout=storage_timeout)
                except Exception:  # NOCC:broad-except(单采集项失败不能中断整轮)
                    logger.exception(
                        "[CollectorLogFlowCheck] storage failed, collector=%s, storage=%s",
                        collector.collector_config_id,
                        storage_type,
                    )
                    storage = {"query_ok": 0, "has_watermark": 0, "receive_time": None}
            records.extend(_build_flow_records(collector, source, storage_type, storage))

        # 每个采集项采样完即发送，后续 Doris 慢查/硬杀不会吞掉前面已采结果。
        # 用绝对截止时间逐批重算预算；发送失败不阻断续采，但必须带回到轮次心跳。
        report_failed, exhausted = _flush_flow_records(records, deadline=item_deadline, cap=report_reserve)
        metric_report_failed += report_failed
        if exhausted:
            # 回退游标，下一轮重采本项；failed 只计采样异常。
            rewound = _set_flow_cursor(total, cursor, processed + failed)
            if rewound is None:
                logger.warning("[CollectorLogFlowCheck] cursor rewind failed, next round may skip collector")
            else:
                next_cursor = rewound
            stopped_early = True
            break
        processed += 1

    # 循环内已逐项 flush，records 此时为空；单独上报轮次心跳。
    skipped = total - processed - failed
    now = _flow_clock()
    records.append(
        {
            "target": "collector_log_flow_check",
            "metrics": {
                "log_collect_check_heartbeat": 1,
                "log_collect_check_duration_seconds": int(now - started_at),
                "log_collect_collector_total": total,
                "log_collect_collector_failed": failed,
                "log_collect_collector_skipped": skipped,
                "log_collect_metric_report_failed": metric_report_failed,
                "log_collect_check_cursor": next_cursor,
            },
            "dimension": {"stage": "round"},
        }
    )

    # 心跳自身的发送结果无法再写回同一条心跳，只能记录日志；此前各批次的失败已带上。
    # 即使预算耗尽也保留最小发送预算，避免整轮静默。
    heartbeat_report_failed, _ = _report_flow_metrics(
        records,
        deadline=hard_deadline,
        cap=heartbeat_reserve,
        minimum_timeout=REPORT_REQUEST_TIMEOUT_MIN,
        now=now,
    )
    if heartbeat_report_failed:
        logger.warning("[CollectorLogFlowCheck] heartbeat report failed, batches=%s", heartbeat_report_failed)
    logger.info(
        "[CollectorLogFlowCheck] finished: collectors=%s processed=%s failed=%s skipped=%s "
        "stopped_early=%s cursor=%s metric_report_failed=%s heartbeat_report_failed=%s cost=%ss",
        total,
        processed,
        failed,
        skipped,
        stopped_early,
        cursor,
        metric_report_failed,
        heartbeat_report_failed,
        int(_flow_clock() - started_at),
    )
