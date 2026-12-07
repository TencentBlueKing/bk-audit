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
import time
from collections import Counter
from datetime import timedelta

from bk_resource import api
from bk_resource.utils.logger import logger
from blueapps.contrib.celery_tools.periodic import periodic_task
from blueapps.core.celery import celery_app
from celery.schedules import crontab
from django.conf import settings
from django.db import DatabaseError, transaction
from django.utils import timezone
from django.utils.translation import gettext

from core.lock import lock
from services.web.tool.async_execution import poll_execution
from services.web.tool.constants import (
    ToolExecutionMode,
    ToolExecutionStatus,
    ToolExecutionTaskType,
    ToolTypeEnum,
)
from services.web.tool.models import Tool, ToolExecution
from services.web.tool.observability import (
    ExecutionTerminalSnapshot,
    ScanMetricSnapshot,
    duration_ms,
    report_execution_terminals_on_commit,
    report_scan_database_error,
    report_scan_finished,
)


@periodic_task(run_every=crontab(minute=settings.BKVISION_UPDATE_CRON_MINUTE))
@lock(
    load_lock_name=lambda tool_uid=None, **kwargs: f"celery:update_bkvision_config:{tool_uid}",
    timeout=settings.BKVISION_UPDATE_TASK_TIMEOUT,
)
def update_bkvision_config(tool_uid: str = None):
    """修改视图是否更新状态"""

    queryset = Tool.all_latest_tools().filter(tool_type=ToolTypeEnum.BK_VISION.value)
    if tool_uid:
        queryset = queryset.filter(uid=tool_uid)
    for tool in queryset.iterator(chunk_size=100):
        try:
            update_tool_bkvision_config(tool)
        except Exception as e:  # NOCC:broad-except(需要处理所有错误)
            logger.error(f"Error processing Tool {tool.uid}: {str(e)}", exc_info=True)


@lock(
    load_lock_name=lambda tool, **kwargs: f"celery:_should_update_bkvision_tool:{tool.uid}",
    timeout=settings.BKVISION_UPDATE_TASK_TIMEOUT,
)
def update_tool_bkvision_config(tool: Tool):
    """更新工具 BKVision 配置"""
    # 从 API 获取 BKVision 配置
    bkvision = api.bk_vision.query_meta(type="dashboard", share_uid=tool.config.get("uid"))
    need_update = _should_update_bkvision_tool(tool, bkvision)
    # 两者状态不一致则更新工具状态
    if need_update != tool.is_bkvision:
        tool.is_bkvision = need_update
        tool.save(update_record=False, update_fields=["is_bkvision"])
        logger.info(f"Tool {tool.uid} bkvision version {tool.version} status updated to {tool.is_bkvision}")


def _values_equal(lhs, rhs) -> bool:
    """以 JSON 方式比较两个默认值，避免 list / dict 顺序差异导致误判。"""
    if lhs == rhs:
        return True
    try:
        return json.dumps(lhs, sort_keys=True, ensure_ascii=False) == json.dumps(
            rhs, sort_keys=True, ensure_ascii=False
        )
    except TypeError:
        return False


def _should_update_bkvision_tool(tool: Tool, bkvision_meta: dict) -> bool:
    """
    基于 QueryMeta 与工具配置的差异判断是否需要更新工具。

    对比策略：
    1. 工具端以 `description` 作为字段唯一标识，记录是否使用默认值及默认值内容；
    2. QueryMeta 端从 filters / variables / constants 中收集交互组件和非内置变量的默认值；
    3. 任意字段缺失、默认值不一致或 QueryMeta 新增字段均视为“需要更新”。
    """

    def mark_should_update(reason: str, detail: dict | None = None) -> bool:
        extra = {"tool_uid": tool.uid, "reason": reason}
        if detail:
            extra.update(detail)
        logger.info("BKVision差异检测触发更新", extra=extra)
        return True

    config = tool.config or {}
    input_variables = config.get("input_variable") or []
    if not isinstance(input_variables, list):
        input_variables = []

    bkvision_data = bkvision_meta.get("data") or {}
    variables = bkvision_data.get("variables") or []
    filters = bkvision_meta.get("filters") or {}
    constants = bkvision_meta.get("constants") or {}

    # 记录 meta 中的变量配置，key 为变量 UID（交互组件或变量 UID 均适用）
    variable_by_uid = {}
    # 非内置变量 UID 集合（需要检查 constants 中的默认值）
    non_builtin_variable_uids = set()
    # meta 中的默认值映射：包含 filters 的默认值，稍后补充非内置 constants
    meta_defaults = {uid: value for uid, value in filters.items() if uid}

    for variable in variables:
        if not isinstance(variable, dict):
            continue
        uid = variable.get("uid")
        if not uid:
            continue
        variable_by_uid[uid] = variable
        if not variable.get("build_in"):
            non_builtin_variable_uids.add(uid)
            flag = variable.get("flag")
            if flag and flag in constants:
                meta_defaults[uid] = constants[flag]

    # filters 中的 UID 集合（交互组件）
    filter_uids = set(filters.keys())

    # 工具端字段配置，key 为 description(uid)，记录是否使用默认值及默认值内容
    tool_fields = {}
    for field in input_variables:
        if not isinstance(field, dict):
            continue
        uid = field.get("description")
        if not uid:
            continue
        uses_default = bool(field.get("is_default_value"))
        tool_fields[uid] = {
            "uses_default": uses_default,
            "default_value": field.get("default_value") if uses_default else None,
        }

    # QueryMeta 中真正需要维护默认值的字段集合
    required_uids = filter_uids | non_builtin_variable_uids

    for uid in required_uids:
        # 工具配置缺少 QueryMeta 中声明的字段，视为差异
        if uid not in tool_fields:
            return mark_should_update("missing_tool_field", {"field_uid": uid})

    for uid, field in tool_fields.items():
        if uid in filter_uids or uid in non_builtin_variable_uids:
            # 对于使用默认值的字段比对默认值内容
            if field["uses_default"]:
                if uid not in meta_defaults:
                    return mark_should_update("missing_meta_default", {"field_uid": uid})
                if not _values_equal(field["default_value"], meta_defaults[uid]):
                    return mark_should_update(
                        "default_value_changed",
                        {
                            "field_uid": uid,
                            "tool_default": field["default_value"],
                            "meta_default": meta_defaults[uid],
                        },
                    )
            continue

        meta_variable = variable_by_uid.get(uid)
        if meta_variable is None and uid not in filter_uids:
            return mark_should_update("meta_field_not_found", {"field_uid": uid})
        if meta_variable and not meta_variable.get("build_in"):
            # QueryMeta 将字段标记为非内置变量，而工具未声明默认值
            return mark_should_update("non_builtin_without_default", {"field_uid": uid})

    return False


def _converge_abandoned_submissions(due, now):
    """收敛全部到期回执，只有赢得数据库写入的扫描记录终态。"""
    submitting = due.filter(status=ToolExecutionStatus.SUBMITTING)
    candidates = submitting.select_for_update().order_by("next_poll_at", "pk").values_list("pk", "source", "created_at")
    database = candidates.db
    submitting = submitting.using(database)
    candidates = candidates.using(database)
    counts: Counter[str] = Counter()
    durations: Counter[str] = Counter()
    batch_size = max(1, settings.API_TOOL_POLL_SCAN_BATCH)
    with transaction.atomic(using=database):
        # 逐批锁定并更新明确的 PK，避免 READ COMMITTED 下把未读到的并发记录计入本批。
        # 派发上限只限制每条 SQL 的规模。所有回执仍在同一事务收敛，迟到的回执不能恢复轮询。
        while candidates_batch := list(candidates[:batch_size]):
            submitting.filter(pk__in=[pk for pk, _, _ in candidates_batch]).update(
                status=ToolExecutionStatus.SUBMIT_UNKNOWN,
                message=gettext("没有取得可用于轮询的受理回执"),
                next_poll_at=None,
                finished_at=now,
                updated_at=now,
            )
            for _, source, created_at in candidates_batch:
                counts[source] += 1
                durations[source] += duration_ms(created_at, now)
        if counts:
            snapshots = (
                ExecutionTerminalSnapshot(
                    source=source,
                    execution_mode=ToolExecutionMode.ASYNC,
                    status=ToolExecutionStatus.SUBMIT_UNKNOWN,
                    count=count,
                    total_duration_ms=durations[source],
                )
                for source, count in counts.items()
            )
            report_execution_terminals_on_commit(*snapshots, using=database)


@periodic_task(run_every=timedelta(seconds=settings.API_TOOL_POLL_SCAN_INTERVAL), ignore_result=True)
@lock("celery:scan_api_tool_executions", timeout=3 * settings.API_TOOL_POLL_SCAN_INTERVAL)
def scan_api_tool_executions():
    """三个扫描周期后可接管失联的扫描，并重新派发仍到期的记录。"""
    started = time.monotonic()
    dispatched = dispatch_failed = oldest_due_ms = 0
    status = "failed"
    database_failed = False
    try:
        now = timezone.now()
        due = ToolExecution.objects.filter(
            task_type=ToolExecutionTaskType.API_TOOL, execution_mode=ToolExecutionMode.ASYNC, next_poll_at__lte=now
        )
        _converge_abandoned_submissions(due, now)
        candidates = list(
            due.filter(status=ToolExecutionStatus.PROCESSING)
            .order_by("next_poll_at", "pk")
            .values_list("pk", "next_poll_at")[: settings.API_TOOL_POLL_SCAN_BATCH]
        )
        if candidates:
            oldest_due_ms = duration_ms(candidates[0][1], now)
        # 保留数据库的到期时间，沿用早 ACK 时也能从丢失投递或 Worker 退出中恢复。
        for execution_id, _ in candidates:
            try:
                poll_api_tool_execution.apply_async(args=(execution_id,))
                dispatched += 1
            except Exception as error:
                dispatch_failed += 1
                logger.warning(
                    "API tool poll dispatch failed",
                    extra={
                        "execution_pk": execution_id,
                        "api_tool_stage": "dispatch",
                        "error_type": type(error).__name__,
                    },
                )
        status = "success"
    except DatabaseError:
        database_failed = True
        raise
    finally:
        report_scan_finished(
            ScanMetricSnapshot(
                status=status,
                duration_ms=int((time.monotonic() - started) * 1000),
                dispatched_count=dispatched,
                dispatch_failed_count=dispatch_failed,
                oldest_due_ms=oldest_due_ms,
            )
        )
        if database_failed:
            report_scan_database_error()


@celery_app.task(time_limit=settings.API_TOOL_POLL_TASK_TIME_LIMIT, ignore_result=True)
@lock(
    load_lock_name=lambda execution_id: f"celery:poll_api_tool_execution:{execution_id}",
    # 锁覆盖单轮 HTTP 和 BKRepo 写入预算，给 Worker 退出留出余量。
    timeout=settings.API_TOOL_POLL_TASK_TIME_LIMIT + 10,
)
def poll_api_tool_execution(execution_id):
    poll_execution(execution_id)
