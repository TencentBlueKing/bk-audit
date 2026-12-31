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
import json
import math
import os
import random
import time
from itertools import islice
from typing import Any, Optional

from bk_resource import api
from bk_resource.settings import bk_resource_settings
from blueapps.contrib.celery_tools.periodic import periodic_task
from blueapps.core.celery import celery_app
from blueapps.utils.logger import logger_celery
from celery.exceptions import MaxRetriesExceededError
from celery.schedules import crontab
from django.conf import settings
from django.core.cache import cache as _cache
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.utils import timezone
from django.utils.translation import gettext
from django_redis.client import DefaultClient
from rest_framework.settings import api_settings

from api.bk_plugins_ai_agent.exceptions import AgentRateLimited
from api.constants import AIAgentCode
from apps.exceptions import MetaConfigNotExistException
from apps.itsm.constants import TicketStatus
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from apps.notice.handlers import ErrorMsgHandler
from apps.sops.constants import SOPSTaskOperation, SOPSTaskStatus
from core.lock import CacheLock, lock
from core.observability import (
    OBSERVATION_METRIC_STATUS_ERROR,
    OBSERVATION_METRIC_STATUS_SUCCESS,
    report_observation_metric,
    set_span_attributes,
    start_observation_span,
)
from core.tenant import get_platform_operator
from core.utils.data import data_chunks
from services.web.bkbase import query as bkbase_query
from services.web.common.ai import (
    AGENT_RETRY_COUNT_HEADER,
    AIAgentTask,
    AIWorkloadQueue,
)
from services.web.common.monitor import (
    AnalyseReportGenerateFailedEvent,
    RiskExportFailedEvent,
)
from services.web.databus.constants import ASSET_RISK_BKBASE_RT_ID_KEY
from services.web.risk.constants import (
    BULK_ADD_EVENT_SIZE,
    RISK_ESQUERY_DELAY_TIME,
    RISK_ESQUERY_SLICE_DURATION,
    RISK_EVENTS_SYNC_TIME,
    AnalyseReportStatus,
    ContentQualityError,
    ItsmVersion,
    RiskStageSyncMethod,
    RiskStatus,
    TicketNodeStatus,
)
from services.web.risk.exceptions import (
    AnalyseReportTitleGenerationError,
    ReportConfigError,
)
from services.web.risk.handlers import (
    BKMAlertSyncHandler,
    EventHandler,
    RiskReportHandler,
)
from services.web.risk.handlers.risk import RiskHandler
from services.web.risk.handlers.risk_export_service import RiskExportService
from services.web.risk.handlers.ticket import (
    AUTO_FLOW_HANDLERS,
    AutoProcess,
    CloseRisk,
    ForApprove,
    TransOperator,
    get_itsm_ticket_status,
)
from services.web.risk.models import (
    AnalyseReport,
    AnalyseReportAgentRequestInfo,
    AnalyseReportErrorInfo,
    AnalyseReportExtraInfo,
    ManualEvent,
    Risk,
    TicketNode,
)
from services.web.risk.observability import (
    RiskFlowAnomalyMetric,
    RiskFlowBatch,
    RiskFlowTask,
    RiskStageTimingMetric,
    flush_task_metrics,
    mark_flow_outcome,
    trace_flow_node,
)
from services.web.risk.report import AIProvider
from services.web.risk.report.markdown import render_ai_markdown
from services.web.risk.report.markdown_extract import extract_markdown_report_body
from services.web.risk.serializers import CreateEventSerializer
from services.web.risk.utils import (
    SOP_STATUS_WRITE_APPLY,
    SOP_STATUS_WRITE_CONFLICT,
    SOP_STATUS_WRITE_RETRY_GRACE,
    SOP_STATUS_WRITE_TERMINAL_KEEP,
    apply_sops_status_to_node,
    get_execution_round,
    get_retry_grace_remaining,
    parse_sops_time,
    resolve_sops_status_write_decision,
)
from services.web.risk.utils.stage_timings import (
    day_start,
    late_stage_days,
    record_approval_result,
    record_confirmation,
    save_approval_times,
    stage_candidates,
    summary,
)
from services.web.strategy_v2.constants import StrategyType
from services.web.strategy_v2.models import Strategy, StrategyRule

cache: DefaultClient = _cache

ANALYSE_REPORT_LOADING_CONTENTS = ("正在思考", "正在思考...", "正在思考……")


def _content_preview(content: str, limit: int = 200) -> str:
    return (content or "").replace("\n", "\\n").replace("\r", "\\r")[:limit]


def _validate_analyse_report_content(content: str, report_id: int) -> str:
    stripped = (content or "").strip()
    reason = ""
    if not stripped:
        reason = "empty"
    elif stripped in ANALYSE_REPORT_LOADING_CONTENTS:
        reason = "loading_only"

    if reason:
        logger_celery.error(
            "[GenerateAnalyseReport] Invalid agent content: report_id=%s, reason=%s, content_size=%s, preview=%s",
            report_id,
            reason,
            len(content or ""),
            _content_preview(content or ""),
        )
        raise ValueError(f"AI分析报告内容异常: {reason}")

    extracted = extract_markdown_report_body(content)
    if extracted is content or extracted == content:
        return content
    if not extracted.strip():
        return content
    logger_celery.info(
        "[GenerateAnalyseReport] Extracted markdown report body: report_id=%s, before=%s, after=%s",
        report_id,
        len(content),
        len(extracted),
    )
    return extracted


REPORT_RETRY_COUNT_HEADER = "risk_report_retry_count"
RENDER_TASK_START_TIME_HEADER = "risk_report_task_start_time"


class RenderRiskReportTask(AIAgentTask):
    """后台风险报告自动渲染任务基类：隔离报告级与限流重试预算，保锁续期并跨重投保留事件水位。"""

    abstract = True

    def __call__(self, *args, **kwargs):
        orig_headers = getattr(self.request, "headers", None)
        headers = dict(orig_headers or {})
        injected_start_time = RENDER_TASK_START_TIME_HEADER not in headers
        if injected_start_time:
            headers[RENDER_TASK_START_TIME_HEADER] = time.time()
            self.request.headers = headers
        try:
            return super().__call__(*args, **kwargs)
        finally:
            if injected_start_time:
                self.request.headers = orig_headers

    def get_task_start_time(self) -> float:
        headers = getattr(self.request, "headers", None) or {}
        raw = headers.get(RENDER_TASK_START_TIME_HEADER)
        return float(raw) if raw is not None else time.time()

    def _build_handler_from_invocation(self, *, args: tuple, kwargs: dict) -> RiskReportHandler | None:
        risk_id = kwargs.get("risk_id") or (args[0] if len(args) > 0 else "")
        task_id = kwargs.get("task_id") or (args[1] if len(args) > 1 else "")
        if not (risk_id and task_id):
            return None
        return RiskReportHandler(
            risk_id=risk_id,
            task_id=task_id,
            checkpoint_key=getattr(self.request, "id", None) or task_id,
            task_start_time=self.get_task_start_time(),
        )

    def before_agent_rate_limit_retry(
        self, *, error: AgentRateLimited, countdown: float, args: tuple, kwargs: dict
    ) -> bool:
        """限流退避重投前续期锁，保证退避期间 report_generating 连续且不放锁；若已失权则放弃重投。"""
        handler = self._build_handler_from_invocation(args=args, kwargs=kwargs)
        if handler is None:
            return True
        return handler.prepare_retry(countdown=countdown)

    def on_agent_rate_limit_retry_error(self, *, error: Exception, args: tuple, kwargs: dict) -> None:
        """限流重投投递 Broker 失败时按所有权释放锁，确保后续事件可恢复。"""
        handler = self._build_handler_from_invocation(args=args, kwargs=kwargs)
        if handler is not None:
            handler._release_lock()

    def retry_report_failure(self, *, handler: RiskReportHandler, countdown: int):
        """按独立报告级重试预算续期保锁并重试；投递失败时兜底释放锁。"""
        from celery.exceptions import Retry

        headers = dict(getattr(self.request, "headers", None) or {})
        report_retries = int(headers.get(REPORT_RETRY_COUNT_HEADER, 0) or 0)
        max_report_retries = int(settings.RENDER_MAX_RETRY)
        if report_retries >= max_report_retries:
            raise MaxRetriesExceededError(f"Risk report retry budget exhausted ({report_retries}/{max_report_retries})")

        if not handler.prepare_retry(countdown=countdown):
            return None

        headers[REPORT_RETRY_COUNT_HEADER] = report_retries + 1
        # 显式初始化独立限流计数，避免后续首次限流退化为读取 Celery 总 request.retries
        headers.setdefault(AGENT_RETRY_COUNT_HEADER, 0)
        celery_retries = int(getattr(self.request, "retries", 0) or 0)
        try:
            return self.retry(
                countdown=countdown,
                max_retries=max(max_report_retries, celery_retries + 1),
                headers=headers,
            )
        except MaxRetriesExceededError:
            raise
        except Exception as retry_err:
            if isinstance(retry_err, Retry):
                raise
            handler._release_lock()
            raise

    def on_agent_rate_limit_exhausted(self, *, error: AgentRateLimited, args: tuple, kwargs: dict) -> None:
        risk_id = kwargs.get("risk_id") or (args[0] if len(args) > 0 else "")
        task_id = kwargs.get("task_id") or (args[1] if len(args) > 1 else "")
        logger_celery.warning(
            "[RenderRiskReportRateLimited] risk_id=%s, task_id=%s, error=%s",
            risk_id,
            task_id,
            error,
        )
        handler = self._build_handler_from_invocation(args=args, kwargs=kwargs)
        if handler is not None:
            handler.handle_max_retries_exceeded(error)


@celery_app.task(
    bind=True,
    base=RenderRiskReportTask,
    queue=AIWorkloadQueue.RISK_SINGLE,
    time_limit=settings.RENDER_TASK_TIMEOUT + 60,  # 宽限 60s
    max_retries=settings.RENDER_MAX_RETRY,
    acks_late=True,  # 任务级别的延迟确认
    rate_limit=settings.RISK_SINGLE_ANALYSE_TASK_RATE_LIMIT,  # 限流：防止下游服务被打爆
)
def render_risk_report(self, risk_id: str, task_id: str):
    """
    渲染风险报告任务（统一逻辑生命周期与尾部原子交接机制）

    工作流：
    1. 严格校验锁所有权并原子续期
    2. 进程内直接执行渲染（复用 AIAgentTask 限流退避与带输入指纹的 checkpoint 断点续跑）
    3. 退避/报告级重试期间保持锁所有权并续期，避免页面提前停轮询或并发重复补跑
    4. 终态（成功或重试耗尽）若有新事件则原子交接锁给唯一补跑任务，否则释放锁
    """
    from celery.exceptions import Retry, SoftTimeLimitExceeded, TimeLimitExceeded

    checkpoint_key = getattr(self.request, "id", None) or task_id
    handler = RiskReportHandler(
        risk_id=risk_id,
        task_id=task_id,
        checkpoint_key=checkpoint_key,
        task_start_time=self.get_task_start_time(),
    )
    try:
        handler.run()
    except AgentRateLimited:
        # 交给 RenderRiskReportTask / AIAgentTask 续期保锁并执行有界退避重投，耗尽后统一收尾。
        raise
    except (SoftTimeLimitExceeded, TimeLimitExceeded):
        # 超时异常需按所有权释放锁，保留最新事件水位供后续恢复，不再重复触发报告重试
        handler._release_lock()
        raise
    except ReportConfigError as exc:
        # 配置无法解析是确定性错误，重试整份报告不会成功。
        logger_celery.warning("[RenderRiskReportConfigError] risk_id=%s, task_id=%s, error=%s", risk_id, task_id, exc)
        handler.handle_max_retries_exceeded(exc)
        raise
    except ContentQualityError as exc:
        logger_celery.info("[RenderRiskReportFailed] risk_id=%s, task_id=%s, error=%s", risk_id, task_id, exc)
        # 模板/接口等永久性质量问题不重试整份报告；只有内容生成类问题允许报告级重试。
        if not exc.retryable:
            handler.handle_max_retries_exceeded(exc)
            raise
        try:
            self.retry_report_failure(handler=handler, countdown=settings.RENDER_RETRY_DELAY)
        except MaxRetriesExceededError:
            handler.handle_max_retries_exceeded(exc)
            raise
    except Exception as exc:
        logger_celery.info("[RenderRiskReportFailed] risk_id=%s, task_id=%s, error=%s", risk_id, task_id, exc)
        try:
            # 失败重试（不传 exc 参数，确保达到上限时 raise MaxRetriesExceededError）
            self.retry_report_failure(handler=handler, countdown=settings.RENDER_RETRY_DELAY)
        except MaxRetriesExceededError:
            # 达到最大重试次数，统一交接或释放锁
            handler.handle_max_retries_exceeded(exc)
            raise
    except BaseException as exc:
        # 兜底硬超时（TimeLimitExceeded）或 Worker 终止信号：按所有权释放锁，保留事件水位供恢复
        if not isinstance(exc, Retry):
            handler._release_lock()
        raise


@periodic_task(run_every=crontab(minute="*/10"), queue="risk", time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:sync_bkm_alert")
def sync_bkm_alert():
    """同步监控告警为审计事件"""

    try:
        BKMAlertSyncHandler().sync()
    except Exception as err:  # NOCC:broad-except(需要处理所有错误)
        logger_celery.exception("[SyncBKMAlertFailed] %s", err)
        ErrorMsgHandler(gettext("Sync BKM Alert Failed"), str(err)).send()


@celery_app.task(queue="risk", time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:add_event")
def add_event(data: list):
    """创建审计事件"""

    EventHandler().add_event(data)


def manual_add_event(data: list):
    """将事件写入 ManualEvent 表"""

    if not data:
        logger_celery.warning("[ManualAddEvent] Empty payload")
        return

    manual_events = []
    for event in data:
        serializer = CreateEventSerializer(data=event)
        if not serializer.is_valid():
            logger_celery.warning("[ManualAddEvent] invalid event: %s", serializer.errors)
            continue
        payload = serializer.validated_data
        payload["event_data"] = json.loads(payload["event_data"])

        # 获取风险元信息（优先级：规则 > 策略）
        strategy_rule_id = payload.get("strategy_rule_id")
        rule = None
        if strategy_rule_id:
            rule = StrategyRule.objects.filter(rule_id=strategy_rule_id).first()

        strategy = Strategy.objects.filter(strategy_id=payload["strategy_id"]).first()

        # 优先级：规则 > 策略
        risk_level = (rule.risk_level if rule else None) or (strategy.risk_level if strategy else None)
        risk_hazard = (rule.risk_hazard if rule else None) or (strategy.risk_hazard if strategy else None)
        risk_guidance = (rule.risk_guidance if rule else None) or (strategy.risk_guidance if strategy else None)

        event_time = datetime.datetime.fromtimestamp(payload["event_time"] / 1000, tz=timezone.get_default_timezone())
        manual_events.append(
            ManualEvent(
                event_content=payload.get("event_content"),
                raw_event_id=payload["raw_event_id"],
                strategy_id=payload["strategy_id"],
                event_evidence=payload.get("event_evidence"),
                event_type=payload.get("event_type"),
                event_data=payload.get("event_data"),
                event_time=event_time,
                event_source=payload.get("event_source"),
                operator=payload.get("operator"),
                strategy_rule_id=strategy_rule_id,
                # 保存风险元信息快照
                risk_level=risk_level,
                risk_hazard=risk_hazard,
                risk_guidance=risk_guidance,
            )
        )
    if not manual_events:
        logger_celery.info("[ManualAddEvent] No valid events to persist")
        return
    ManualEvent.objects.bulk_create(manual_events, batch_size=BULK_ADD_EVENT_SIZE)
    logger_celery.info("[ManualAddEvent] Saved %s manual events", len(manual_events))


def _build_manual_event_time_range(event_time: datetime.datetime, window: datetime.timedelta) -> tuple[str, str]:
    aware_time = event_time
    if timezone.is_naive(aware_time):
        aware_time = timezone.make_aware(aware_time, timezone.get_default_timezone())
    local_time = timezone.localtime(aware_time)
    start_time = (local_time - window).strftime(api_settings.DATETIME_FORMAT)
    end_time = (local_time + window).strftime(api_settings.DATETIME_FORMAT)
    return start_time, end_time


def report_risk_export_failed_event(username: str, risk_count: int, error: Exception) -> None:
    """风险导出耗尽重试后上报监控事件。"""

    event = RiskExportFailedEvent(
        target=username,
        context={"username": username, "risk_count": str(risk_count)},
        extra={"error": str(error)},
    )
    event.async_report()


@celery_app.task(
    bind=True,
    max_retries=settings.RISK_EXPORT_TASK_MAX_RETRY,
    time_limit=settings.RISK_EXPORT_TASK_TIME_LIMIT,
    acks_late=True,  # 任务级别的延迟确认
)
def export_risks_to_mail(self, username: str, risk_ids: list[str], risk_view_type: str, requested_at: str) -> dict:
    """异步导出风险并通过邮件附件发送给当前用户。"""

    total = len(risk_ids)
    metric_started_at = time.perf_counter()
    with start_observation_span(
        "risk.export_risks_to_mail",
        attributes={
            "bk_audit.service": "risk",
            "bk_audit.operation": "export_risks_to_mail",
            "bk_audit.risk.count": total,
            "bk_audit.risk.view_type": risk_view_type,
        },
    ) as span:
        logger_celery.info(
            "[RiskExportTask] start username=%s total=%s risk_view_type=%s requested_at=%s",
            username,
            total,
            risk_view_type,
            requested_at,
        )
        self.update_state(state="RUNNING", meta={"current": 0, "total": total})
        service = RiskExportService(
            username=username,
            risk_ids=risk_ids,
            risk_view_type=risk_view_type,
        )
        try:
            with start_observation_span(
                "risk.export_risks_to_mail.build_file",
                attributes={
                    "bk_audit.service": "risk",
                    "bk_audit.operation": "export_risks_to_mail",
                    "bk_audit.stage": "build_file",
                    "bk_audit.risk.count": total,
                    "bk_audit.risk.view_type": risk_view_type,
                },
            ):
                export_file = service.build_export_file()
            set_span_attributes(span, {"bk_audit.export.total": export_file.total})
            logger_celery.info(
                "[RiskExportTask] export file built username=%s total=%s filename=%s",
                username,
                export_file.total,
                export_file.filename,
            )
            self.update_state(state="PROGRESS", meta={"current": total, "total": total})
            logger_celery.info(
                "[RiskExportTask] send mail start username=%s total=%s filename=%s",
                username,
                export_file.total,
                export_file.filename,
            )
            with start_observation_span(
                "risk.export_risks_to_mail.send_mail",
                attributes={
                    "bk_audit.service": "risk",
                    "bk_audit.operation": "export_risks_to_mail",
                    "bk_audit.stage": "send_mail",
                    "bk_audit.risk.count": export_file.total,
                    "bk_audit.risk.view_type": risk_view_type,
                },
            ):
                service.send_mail(export_file=export_file, requested_at=requested_at)
            logger_celery.info(
                "[RiskExportTask] mail sent username=%s total=%s filename=%s",
                username,
                export_file.total,
                export_file.filename,
            )
            report_observation_metric(
                name="risk.export_risks_to_mail",
                started_at=metric_started_at,
                status=OBSERVATION_METRIC_STATUS_SUCCESS,
                dimensions={
                    "service": "risk",
                    "operation": "export_risks_to_mail",
                    "risk_view_type": risk_view_type,
                    "business_status": "success",
                },
            )
            return {"total": export_file.total, "filename": export_file.filename}
        except Exception as exc:
            retries = getattr(self.request, "retries", 0)
            max_retries = self.max_retries
            try:
                if retries >= max_retries:
                    raise MaxRetriesExceededError()
                set_span_attributes(span, {"bk_audit.retry.current": retries, "bk_audit.retry.max": max_retries})
                logger_celery.warning(
                    "[RiskExportTaskRetrying] username=%s total=%s retries=%s max_retries=%s countdown=%s error=%s",
                    username,
                    total,
                    retries,
                    max_retries,
                    settings.RISK_EXPORT_TASK_RETRY_DELAY,
                    exc,
                    exc_info=True,
                )
                # 不传 exc，确保达到最大重试次数时 Celery 抛 MaxRetriesExceededError。
                raise self.retry(countdown=settings.RISK_EXPORT_TASK_RETRY_DELAY)
            except MaxRetriesExceededError:
                logger_celery.error(
                    "[RiskExportTaskFailed] username=%s total=%s retries=%s max_retries=%s",
                    username,
                    total,
                    retries,
                    max_retries,
                    exc_info=(type(exc), exc, exc.__traceback__),
                )
                report_observation_metric(
                    name="risk.export_risks_to_mail",
                    started_at=metric_started_at,
                    status=OBSERVATION_METRIC_STATUS_ERROR,
                    error_type=exc.__class__.__name__,
                    dimensions={
                        "service": "risk",
                        "operation": "export_risks_to_mail",
                        "risk_view_type": risk_view_type,
                        "business_status": "failed",
                    },
                )
                report_risk_export_failed_event(username=username, risk_count=total, error=exc)
                # 让 Celery 最终 FAILURE 记录原始业务异常，而不是 MaxRetriesExceededError。
                raise exc


def _sync_manual_event_status(batch_size: int = 100, window: datetime.timedelta = datetime.timedelta(hours=1)) -> None:
    events = list(ManualEvent.objects.filter(manual_synced=False).order_by("manual_event_id")[:batch_size])
    if not events:
        return

    start_times: list[str] = []
    end_times: list[str] = []
    manual_event_ids: list[str] = []
    for event in events:
        start_time, end_time = _build_manual_event_time_range(event.event_time, window)
        start_times.append(start_time)
        end_times.append(end_time)
        manual_event_ids.append(str(event.manual_event_id))

    search_start = min(start_times)
    search_end = max(end_times)
    manual_event_id_param = ",".join(manual_event_ids)
    page_size = max(len(events), 10)

    try:
        resp = (
            EventHandler.search_event_es(
                namespace=settings.DEFAULT_NAMESPACE,
                start_time=search_start,
                end_time=search_end,
                page=1,
                page_size=page_size,
                manual_event_id=manual_event_id_param,
            )
            or {}
        )
    except Exception as err:  # NOCC:broad-except(需要处理所有错误)
        logger_celery.warning(
            "[SyncManualEventStatus] search failed for manual_event_ids=%s: %s",
            manual_event_id_param,
            err,
        )
        return

    results = resp.get("results") or []
    synced_ids = {
        int(item["manual_event_id"])
        for item in results
        if isinstance(item, dict) and item.get("manual_event_id") is not None
    }

    if synced_ids:
        ManualEvent.objects.filter(manual_event_id__in=synced_ids, manual_synced=False).update(manual_synced=True)
        logger_celery.info("[SyncManualEventStatus] Updated %s manual events", len(synced_ids))


@periodic_task(
    run_every=datetime.timedelta(seconds=10),
    queue="risk",
    time_limit=30,
)
@lock(lock_name="celery:sync_manual_event_status", timeout=30)
def sync_manual_event_status():
    """同步已入 ES 的手工事件状态"""

    _sync_manual_event_status()


def _sync_manual_risk_status(batch_size: int = 500) -> None:
    try:
        table_id = GlobalMetaConfig.get(
            config_key=ASSET_RISK_BKBASE_RT_ID_KEY,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=settings.DEFAULT_NAMESPACE,
        )
    except MetaConfigNotExistException as err:  # NOCC:broad-except(配置缺失时只记录)
        logger_celery.warning("[SyncManualRiskStatus] skip because config missing: %s", err)
        return
    table_ref = table_id
    if not table_ref:
        logger_celery.warning("[SyncManualRiskStatus] skip because table id is empty")
        return

    unsynced_ids = list(Risk.objects.filter(manual_synced=False).values_list("risk_id", flat=True))
    if not unsynced_ids:
        return

    for chunk in data_chunks(unsynced_ids, batch_size):
        id_clause = f"""({','.join(f"'{item}'" for item in chunk)})"""
        sql = f"SELECT risk_id FROM {table_ref}.doris WHERE risk_id IN {id_clause}"
        logger_celery.info("[SyncManualRiskStatus] Executing SQL: %s", sql)
        resp = bkbase_query.query_sync(sql=sql, scene="risk_manual_status") or {}
        found_ids = {row.get("risk_id") for row in resp.get("list") or [] if row.get("risk_id")}
        if found_ids:
            _ = Risk.objects.filter(risk_id__in=found_ids, manual_synced=False).update(manual_synced=True)
            logger_celery.info("[SyncManualRiskStatus] Updated %s risks in chunk", found_ids)


@periodic_task(
    run_every=datetime.timedelta(seconds=10),
    queue="risk",
    time_limit=30,
)
@lock(lock_name="celery:sync_manual_risk_status", timeout=30)
def sync_manual_risk_status():
    """同步已入 BKBase 的手工风险状态"""

    _sync_manual_risk_status()


@periodic_task(
    run_every=crontab(minute="0", hour=os.getenv("BKAPP_GENERATE_RISK_FROM_EVENT_SCHEDULE", "*")),
    queue="risk",
    time_limit=int(os.getenv("BKAPP_GENERATE_RISK_FROM_EVENT_TIMEOUT", settings.DEFAULT_CACHE_LOCK_TIMEOUT)),
)
@lock(
    lock_name="celery:generate_risk_from_event",
    timeout=int(os.getenv("BKAPP_GENERATE_RISK_FROM_EVENT_TIMEOUT", settings.DEFAULT_CACHE_LOCK_TIMEOUT)),
)
def generate_risk_from_event():
    """从审计事件创建风险"""

    # 初始化时间
    start_time = datetime.datetime.now() - datetime.timedelta(days=RISK_EVENTS_SYNC_TIME)
    end_time = start_time + datetime.timedelta(seconds=RISK_ESQUERY_SLICE_DURATION)
    task_end_time = datetime.datetime.now() - datetime.timedelta(seconds=RISK_ESQUERY_DELAY_TIME)

    try:
        while end_time <= task_end_time:
            # 生成风险
            RiskHandler().generate_risk_from_event(
                start_time=start_time,
                end_time=end_time,
                extra_filter=Q(strategy_type=StrategyType.MODEL.value),
            )
            logger_celery.info("[GenerateRiskFinished] %s ~ %s", start_time, end_time)
            # 滚动时间
            start_time = end_time
            end_time = start_time + datetime.timedelta(seconds=RISK_ESQUERY_SLICE_DURATION)
    except Exception as err:  # NOCC:broad-except(需要处理所有错误)
        # 异常通知
        logger_celery.exception("[GenerateRiskFailed] %s", err)
        ErrorMsgHandler(gettext("Generate Risk Failed"), str(err)).send()


def _resolve_fanout_rate(total: int) -> int:
    """按候选数和排空窗口计算扇出速率，避免一个 tick 内集中打满下游配额。"""

    if total:
        window = max(int(settings.SOPS_SYNC_FANOUT_WINDOW_SECONDS or 0), 1)
        safety = min(max(float(settings.SOPS_SYNC_FANOUT_SAFETY or 0), 0.1), 1.0)
        rate = math.ceil(total / (window * safety))
    else:
        rate = settings.SOPS_SYNC_FANOUT_RATE_MIN
    rate = min(max(rate, settings.SOPS_SYNC_FANOUT_RATE_MIN), settings.SOPS_SYNC_FANOUT_RATE_MAX)
    return max(rate, 1)


# 回调超时对账宽限期（秒）：有回调 token 的节点超过该时长未同步才进入兜底。
_CALLBACK_RECONCILE_STALE_SECONDS = 1800
# process_one_risk 撞锁延迟重投间隔与上限。
_PROCESS_LOCK_RETRY_DELAY_SECONDS = 30
_PROCESS_LOCK_RETRY_MAX = 3


def _build_process_risk_candidates():
    """构造 process_risk_ticket 候选：按最新正式审批/套餐节点判断，旧 RUNNING 节点不挡住新节点补偿。"""

    latest_task_node = TicketNode.objects.filter(
        risk_id=OuterRef("risk_id"),
        action__in=[ForApprove.__name__, AutoProcess.__name__],
        is_test=False,
    ).order_by("-timestamp", "-id")
    latest_task_status = Subquery(latest_task_node.values("status")[:1])
    latest_task_id = Subquery(latest_task_node.values("id")[:1])
    latest_task_action = Subquery(latest_task_node.values("action")[:1])
    return (
        Risk.objects.filter(strategy__is_formal=True)
        .annotate(
            latest_task_status=latest_task_status,
            latest_task_id=latest_task_id,
            latest_task_action=latest_task_action,
        )
        .filter(
            Q(status=RiskStatus.NEW)
            | (
                Q(status__in=[RiskStatus.FOR_APPROVE, RiskStatus.AUTO_PROCESS])
                & (Q(latest_task_status__isnull=True) | ~Q(latest_task_status=TicketNodeStatus.RUNNING))
            )
        )
        .only("risk_id", "strategy", "status")
    )


def _build_process_task_kwargs(risk) -> dict:
    """周期补偿按当前有效节点触发，避免无 trigger 时优先选中旧 RUNNING 节点。"""

    kwargs = {"risk_id": risk.risk_id}
    expected_action = {
        RiskStatus.FOR_APPROVE: ForApprove.__name__,
        RiskStatus.AUTO_PROCESS: AutoProcess.__name__,
    }.get(risk.status)
    if expected_action and getattr(risk, "latest_task_action", None) == expected_action:
        trigger_node_id = getattr(risk, "latest_task_id", None)
        if trigger_node_id:
            kwargs["trigger_node_id"] = str(trigger_node_id)
    return kwargs


@periodic_task(
    run_every=crontab(minute=settings.PROCESS_ONE_RISK_PERIODIC_TASK_MINUTE),
    queue="risk",
    time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT,
)
@lock(
    lock_name="celery:process_risk_ticket",
    load_lock_name=lambda **kwargs: f"celery:process_risk_ticket:{kwargs['risk_id'] if kwargs else None}",
)
def process_risk_ticket(*, risk_id: str = None, manual: bool = False):
    """自动处理风险单"""

    # 检测是否开启自动流转
    if not settings.ENABLE_PROCESS_RISK_TASK:
        return

    # 获取风险：正常等待外部回调/同步的单不在此推进，只保留本地状态兜底候选。
    risks = _build_process_risk_candidates()
    if risk_id:
        risks = risks.filter(risk_id=risk_id)

    # 周期全量扫描的 fan-out 按速率 + 抖动铺开，避免瞬时打满 SOPS 网关配额；
    # 手动/指定单 risk 的路径保持立即执行。
    if risk_id is None and not manual and settings.ENABLE_MULTI_PROCESS_RISK:
        total = risks.count()
        rate = _resolve_fanout_rate(total)
        jitter = max(float(settings.SOPS_SYNC_FANOUT_JITTER or 0), 0.0)
        for index, risk in enumerate(risks.iterator()):
            process_one_risk.apply_async(
                kwargs=_build_process_task_kwargs(risk),
                countdown=index / rate + random.uniform(0, jitter),
            )
            logger_celery.info("[ProcessRiskTicket] Scheduled %s", risk.risk_id)
        return

    # 逐个处理
    for risk in risks:
        task_kwargs = _build_process_task_kwargs(risk)
        # manual=True 来自请求线程（手动建单），必须 delay，链式不允许跑在请求线程
        if manual or settings.ENABLE_MULTI_PROCESS_RISK:
            process_one_risk.delay(**task_kwargs)
            logger_celery.info("[ProcessRiskTicket] Scheduled %s", risk.risk_id)
        else:
            logger_celery.info("[ProcessRiskTicket] Sync-Running %s", risk.risk_id)
            process_one_risk(**task_kwargs)


# 风险仍处于自动流转的状态；只有离开这些状态才清除失败计数
_AUTO_FLOW_STATUSES = (RiskStatus.NEW, RiskStatus.FOR_APPROVE, RiskStatus.AUTO_PROCESS)


@celery_app.task(
    base=RiskFlowTask,
    queue="risk",
    time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT,
)
def process_one_risk(*, risk_id: str, chain_depth: int = 0, trigger_node_id: Optional[str] = None):
    """
    处理单个风险的单个流转步骤。

    每次只执行当前状态对应的一个 handler。handler 事务提交后，若状态推进到
    下一个 handler，则释放锁后重新投递本任务；否则结束，等待周期扫描或外部回调。
    """

    lock_name = f"celery:process_one_risk:{risk_id}"
    lock_retry_key = f"process_one_risk:lock_retry:{risk_id}"
    next_task_kwargs = None
    process_name = ""
    with CacheLock(lock_name=lock_name, timeout=settings.DEFAULT_CACHE_LOCK_TIMEOUT) as acquired:
        if not acquired:
            logger_celery.warning("[CacheLockCheckFailed] MultiProcessRunning %s", lock_name)
            retry_times = cache.get(lock_retry_key, default=0)
            if retry_times < _PROCESS_LOCK_RETRY_MAX:
                cache.set(
                    lock_retry_key,
                    retry_times + 1,
                    timeout=(_PROCESS_LOCK_RETRY_MAX + 1) * _PROCESS_LOCK_RETRY_DELAY_SECONDS,
                )
                try:
                    retry_kwargs = {"risk_id": risk_id, "chain_depth": chain_depth}
                    if trigger_node_id:
                        retry_kwargs["trigger_node_id"] = trigger_node_id
                    process_one_risk.apply_async(
                        kwargs=retry_kwargs,
                        countdown=_PROCESS_LOCK_RETRY_DELAY_SECONDS,
                    )
                except Exception as err:  # NOCC:broad-except(投递失败仍由周期兜底)
                    logger_celery.exception("[ProcessRiskTicket] Schedule lock retry failed %s %s", risk_id, err)
            return
        cache.delete(lock_retry_key)

        risk = None
        cache_key = ""
        process_class = None
        try:
            # 获取风险
            risk = Risk.objects.get(risk_id=risk_id)
            cache_key = f"process_one_risk:fail:{risk.risk_id}"
            process_class = next((handler for handler in AUTO_FLOW_HANDLERS if handler.match(risk)), None)
            if not process_class:
                return

            process_name = process_class.__name__
            logger_celery.info("[ProcessRiskTicket] %s Start %s", process_name, risk.risk_id)
            # 每个任务只推进一个 handler，避免长事务和 handler 内嵌套调用。
            handler = process_class(
                risk_id=risk.risk_id,
                operator=get_platform_operator(),
                trigger_node_id=trigger_node_id,
            )
            handler.run()
        except Exception as err:  # NOCC:broad-except(需要处理所有错误)
            # 没有匹配到 handler 时，异常来自查询/代码本身，交给上层处理
            if process_class is None:
                raise

            # 获取失败次数
            retry_times = cache.get(key=cache_key, default=1)
            mark_flow_outcome("failed")
            logger_celery.exception("[ProcessRiskTicket] %s Error %s %s", process_name, risk.risk_id, err)
            # 先落失败计数，再做通知等可能失败的副作用，避免通知异常导致计数不增长、无限重试
            if retry_times < settings.PROCESS_RISK_MAX_RETRY:
                cache.set(
                    key=cache_key,
                    value=retry_times + 1,
                    timeout=(settings.PROCESS_RISK_MAX_RETRY + 1) * settings.DEFAULT_CACHE_LOCK_TIMEOUT,
                )
            title = gettext("Process Risk Ticket Failed")
            content = gettext("ProcessClass: %s\nRiskID: %s(%d/%d)\nError: %s") % (
                process_name,
                risk.risk_id,
                retry_times,
                settings.PROCESS_RISK_MAX_RETRY,
                err,
            )
            try:
                ErrorMsgHandler(title, content).send()
            except Exception:  # NOCC:broad-except(通知失败不能挡住计数和转人工)
                logger_celery.exception("[ProcessRiskTicket] Notify failed %s", risk.risk_id)
            # 失败达到最大次数转人工
            if retry_times >= settings.PROCESS_RISK_MAX_RETRY:
                # 转人工不能再次依赖可能已失败的租户管理员查询。
                TransOperator(risk_id=risk.risk_id, operator=bk_resource_settings.PLATFORM_AUTH_ACCESS_USERNAME).run(
                    new_operators=TransOperator.load_security_person(),
                    description=gettext("风险自动流转失败，转为安全接口人处理"),
                )
                # 转人工成功后再删计数；失败时保留，下一轮仍封顶直接再转
                cache.delete(key=cache_key)
        else:
            try:
                # handler.run() 内的事务已经提交；按最新状态决定失败计数和下一步。
                risk.refresh_from_db(fields=["status"])
                if risk.status in _AUTO_FLOW_STATUSES:
                    current = cache.get(key=cache_key)
                    if current:
                        cache.set(
                            key=cache_key,
                            value=current,
                            timeout=(settings.PROCESS_RISK_MAX_RETRY + 1) * settings.DEFAULT_CACHE_LOCK_TIMEOUT,
                        )
                else:
                    cache.delete(key=cache_key)

                if handler.next_step_required and chain_depth + 1 < len(AUTO_FLOW_HANDLERS):
                    next_task_kwargs = {"risk_id": risk.risk_id, "chain_depth": chain_depth + 1}
                    logger_celery.info("[ProcessRiskTicket] Schedule next step for %s", risk.risk_id)
            except Exception as err:  # NOCC:broad-except(成功后的收尾失败不能覆盖已完成流转)
                logger_celery.exception("[ProcessRiskTicket] PostProcess Error %s %s", risk_id, err)
        finally:
            logger_celery.info("[ProcessRiskTicket] End %s", risk_id)

    if next_task_kwargs:
        try:
            process_one_risk.delay(**next_task_kwargs)
        except Exception as err:  # NOCC:broad-except(投递失败由周期扫描兜底)
            logger_celery.exception("[ProcessRiskTicket] Schedule next step failed %s %s", risk_id, err)


def _sync_approve_node_status(node: TicketNode, ticket: dict) -> bool:
    """同步审批类节点（ForApprove）的 ITSM 工单状态到节点。"""
    try:
        status = None
        if node.itsm_version == ItsmVersion.V4:
            ticket_id = str(ticket.get("id") or "")
            if ticket_id:
                status = get_itsm_ticket_status(ticket_id)
        elif node.itsm_version == ItsmVersion.V3:
            sn = ticket.get("sn")
            if sn:
                status = api.bk_itsm.ticket_approve_result(sn=[sn])[0]
    except Exception:
        mark_flow_outcome("sync_failed")
        _record_sync_failure(node)
        raise

    if status is None:
        node.status = TicketNodeStatus.FINISHED
        return False

    existing_status = (node.process_result or {}).get("status") or {}
    if (
        existing_status.get("current_status") in TicketStatus.get_finished_status()
        and status.get("current_status") not in TicketStatus.get_finished_status()
    ):
        # 终态单调保护：已结束审批不因随后一次 RUNNING 响应被降级。
        node.status = TicketNodeStatus.FINISHED
        return False

    node.process_result["status"] = status
    node.status = (
        TicketNodeStatus.FINISHED
        if status["current_status"] in TicketStatus.get_finished_status()
        else TicketNodeStatus.RUNNING
    )
    return True


_DETAIL_RETRY_DELAYS = (5, 15, 30)


@celery_app.task(base=RiskFlowTask, queue="risk", time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
def fetch_approval_times(node_id: str, sn: str, current_status: str, retry: int = 0) -> None:
    """V3 仅在首次确认时投递补查，详情暂不可用时由补查任务自行重试。"""
    try:
        detail = api.bk_itsm.get_ticket_info(sn=sn)
    except Exception:  # NOCC:broad-except(外部详情查询失败时限次补查)
        reason = "query_failed"
        logger_celery.warning("[RiskApproval] detail query failed node_id=%s sn=%s", node_id, sn, exc_info=True)
    else:
        status = detail.get("current_status")
        if detail.get("sn") != sn or (status != current_status and status in TicketStatus.get_finished_status()):
            logger_celery.warning(
                "[RiskApproval] detail mismatch node_id=%s sn=%s actual_sn=%s expected=%s actual=%s",
                node_id,
                sn,
                detail.get("sn"),
                current_status,
                status,
            )
            mark_flow_outcome("sync_failed")
            return
        reason = "missing_times" if status == current_status else "status_pending"
        if status == current_status and save_approval_times(
            node_id, parse_sops_time(detail.get("create_at")), parse_sops_time(detail.get("end_at"))
        ):
            return

    mark_flow_outcome("sync_failed")
    if retry >= len(_DETAIL_RETRY_DELAYS):
        logger_celery.error("[RiskApproval] detail retries exhausted node_id=%s sn=%s reason=%s", node_id, sn, reason)
        return
    fetch_approval_times.apply_async(
        kwargs={"node_id": node_id, "sn": sn, "current_status": current_status, "retry": retry + 1},
        countdown=_DETAIL_RETRY_DELAYS[retry],
    )


def _apply_auto_process_status(node: TicketNode, status: dict, task_id: str) -> None:
    """回填 AutoProcess 节点任务状态及派生展示字段，不修改节点终态/流转状态。"""
    apply_sops_status_to_node(node, status, task_id=task_id, mark_node_status=False)


_SYNC_ONE_FAIL_PREFIX = "risk:sync_one_fail:"
_SYNC_ONE_FAIL_TTL = 24 * 60 * 60
_RISK_LONG_TERM_CLOSE_DAYS = 365
_LONG_TERM_REVOKED_TTL = 24 * 60 * 60
_LONG_TERM_REVOKED_PREFIX = "risk:long_term_revoked:"
_LONG_TERM_CLEANUP_ATTEMPTS_PREFIX = "risk:long_term_cleanup_attempts:"
_LONG_TERM_CLEANUP_GIVEUP_PREFIX = "risk:long_term_cleanup_giveup:"
_LONG_TERM_CLEANUP_MAX_ATTEMPTS = 3
_LONG_TERM_CLEANUP_ATTEMPTS_TTL = 7 * 24 * 60 * 60
_LONG_TERM_CLEANUP_GIVEUP_TTL = 30 * 24 * 60 * 60

_SYNC_FAILURE_RATE_LIMITED = "rate_limited"
_SYNC_FAILURE_TRANSIENT = "transient"
_SYNC_FAILURE_EXTERNAL_DATA = "external_data_error"
_SYNC_FAILURE_TASK_NOT_FOUND = "task_not_found"
_SYNC_FAILURE_UNKNOWN = "unknown"
_LONG_TERM_CLEANUP_ERROR_TYPES = {_SYNC_FAILURE_EXTERNAL_DATA, _SYNC_FAILURE_TASK_NOT_FOUND}


class _SopsSyncQueryError(Exception):
    """仅包裹 SOPS get_task_status 调用异常，用于和本地处理异常隔离。"""

    def __init__(self, original: Exception, *, task_id: str, execution_round: int):
        self.original = original
        self.task_id = task_id
        self.execution_round = execution_round
        super().__init__(str(original))


def _sync_streak_key(node):
    # 成功同步或重试会刷新 last_synced_at，旧失败计数随之失效。
    return f"risk:sync_streak:{node.pk}:{node.last_synced_at}"


def _record_sync_failure(node):
    if node.is_test or node.status != TicketNodeStatus.RUNNING:
        return
    key = _sync_streak_key(node)
    try:
        if not cache.add(key, 1, timeout=_SYNC_ONE_FAIL_TTL):
            cache.incr(key)
    except Exception:  # NOCC:broad-except(监控失败不影响同步和清理)
        logger_celery.exception("[RiskFlowAnomaly] Failed to record sync failure node_id=%s", node.pk)


def _sync_one_fail_key(node_id: str) -> str:
    return f"{_SYNC_ONE_FAIL_PREFIX}{node_id}"


def _long_term_revoked_key(risk_id: str) -> str:
    return f"{_LONG_TERM_REVOKED_PREFIX}{risk_id}"


def _long_term_cleanup_attempts_key(risk_id: str) -> str:
    return f"{_LONG_TERM_CLEANUP_ATTEMPTS_PREFIX}{risk_id}"


def _long_term_cleanup_giveup_key(risk_id: str) -> str:
    return f"{_LONG_TERM_CLEANUP_GIVEUP_PREFIX}{risk_id}"


def _extract_api_error_fields(err: Exception) -> tuple[Optional[int], object, Optional[str], Optional[str]]:
    status_code = getattr(err, "status_code", None)
    data = getattr(err, "data", None)
    code = None
    message = None
    request_id = None
    if isinstance(data, dict):
        code = data.get("code")
        message = data.get("message")
        request_id = data.get("request_id") or data.get("requestId")
    return status_code, code, message, request_id


def _classify_sops_sync_error(err: Exception) -> str:
    """按当前线上已知文案分类 SOPS 查询错误；未知错误不触发自动清理。"""

    message = str(err or "")
    status_code, data_code, _, _ = _extract_api_error_fields(err)
    if "API rate limit exceeded by resource strategy" in message or status_code == 429:
        return _SYNC_FAILURE_RATE_LIMITED
    if "add node name error" in message:
        return _SYNC_FAILURE_EXTERNAL_DATA
    if "数据不存在错误" in message or ("TaskFlowInstance(" in message and "does not exist" in message):
        return _SYNC_FAILURE_TASK_NOT_FOUND
    if (
        "The server did not send any data in the allotted time." in message
        or "Request backend service timeout" in message
        or "[1650401]" in message
        or "[1650200]" in message
        or "Bad Gateway" in message
        or status_code in (502, 503, 504)
    ):
        return _SYNC_FAILURE_TRANSIENT
    if data_code is not None and str(data_code) in ("429",):
        return _SYNC_FAILURE_RATE_LIMITED
    return _SYNC_FAILURE_UNKNOWN


def _log_sops_sync_error(node_id: str, task_id: str, err: Exception, failure_type: str) -> None:
    status_code, data_code, data_message, request_id = _extract_api_error_fields(err)
    logger_celery.error(
        "[SyncAutoResult] Error node_id=%s task_id=%s error_type=%s exception=%s "
        "status_code=%s code=%s request_id=%s message=%s error=%s",
        node_id,
        task_id,
        failure_type,
        type(err).__name__,
        status_code,
        data_code,
        request_id,
        data_message,
        str(err),
    )


def _node_effective_execution_ts(node: TicketNode) -> float:
    base_ts = float(node.timestamp or 0)
    last_retry_at = (node.process_result or {}).get("last_retry_at")
    if last_retry_at is None:
        return base_ts
    try:
        return max(base_ts, float(last_retry_at))
    except (TypeError, ValueError):
        return base_ts


def _is_long_term_eligible_auto_node(node: TicketNode, cutoff_ts: float) -> bool:
    process_result = node.process_result or {}
    if process_result.get("retry_history") and process_result.get("last_retry_at") is None:
        return False
    return (
        node.action == AutoProcess.__name__
        and not node.is_test
        and node.status == TicketNodeStatus.RUNNING
        and _node_effective_execution_ts(node) <= cutoff_ts
    )


def _revoke_long_term_auto_process_nodes(
    risk_id: str,
    nodes: list[TicketNode],
    *,
    confirmed_missing_node_ids: Optional[set[str]] = None,
) -> tuple[bool, dict[str, str]]:
    """自动关单前撤销本轮确定的老节点；查询/撤销遇到非不可恢复错误时放弃本次清理。"""

    confirmed_missing_node_ids = confirmed_missing_node_ids or set()
    terminal_states: dict[str, str] = {}
    for node in nodes:
        node_key = str(node.id)
        if node_key in confirmed_missing_node_ids:
            terminal_states[node_key] = SOPSTaskStatus.EXPIRED.value
            continue
        task_id = str((node.process_result or {}).get("task", {}).get("task_id", "") or "")
        if not task_id:
            logger_celery.warning(
                "[SyncAutoResult] long-term failure revoke skipped: missing task_id risk_id=%s node_id=%s",
                risk_id,
                node.id,
            )
            terminal_states[node_key] = SOPSTaskStatus.EXPIRED.value
            continue
        try:
            status = api.bk_sops.get_task_status(task_id=task_id, bk_biz_id=settings.DEFAULT_BK_BIZ_ID)
        except Exception as err:  # NOCC:broad-except(仅不可恢复外部错误继续撤销)
            failure_type = _classify_sops_sync_error(err)
            if failure_type == _SYNC_FAILURE_TASK_NOT_FOUND:
                terminal_states[node_key] = SOPSTaskStatus.EXPIRED.value
                continue
            if failure_type not in _LONG_TERM_CLEANUP_ERROR_TYPES:
                logger_celery.warning(
                    "[SyncAutoResult] long-term revoke pre-query non-cleanup error "
                    "risk_id=%s node_id=%s task_id=%s type=%s err=%s",
                    risk_id,
                    node.id,
                    task_id,
                    failure_type,
                    err,
                )
                return False, {}
            status = None
        if isinstance(status, dict) and _is_sops_terminal_state(status.get("state")):
            # 任务实际已结束（已结束任务调用撤销可能报错），无需撤销，按已结束继续关单。
            terminal_states[node_key] = str(status.get("state") or "")
            continue
        try:
            api.bk_sops.operate_task(
                bk_biz_id=settings.DEFAULT_BK_BIZ_ID,
                task_id=task_id,
                action=SOPSTaskOperation.REVOKE,
            )
        except Exception as err:  # NOCC:broad-except(撤销失败计入清理失败次数)
            logger_celery.warning(
                "[SyncAutoResult] long-term failure revoke failed risk_id=%s node_id=%s task_id=%s err=%s",
                risk_id,
                node.id,
                task_id,
                err,
            )
            return False, {}
        terminal_states[node_key] = SOPSTaskStatus.REVOKED.value
    return True, terminal_states


def _finish_long_term_nodes(nodes: list[TicketNode], terminal_states: dict[str, str]) -> None:
    now = timezone.now()
    for node in nodes:
        result = dict(node.process_result or {})
        status_info = dict(result.get("status") or {})
        terminal_state = terminal_states.get(str(node.id))
        if terminal_state:
            status_info["state"] = terminal_state
            result["status"] = status_info
        node.process_result = result
        node.status = TicketNodeStatus.FINISHED
        node.last_synced_at = now
    if nodes:
        TicketNode.objects.bulk_update(nodes, ["process_result", "status", "last_synced_at"])


def _record_long_term_cleanup_failure(risk_id: str, node_id: str, err: Exception) -> None:
    attempts_key = _long_term_cleanup_attempts_key(risk_id)
    attempts = int(cache.get(attempts_key, default=0) or 0) + 1
    cache.set(attempts_key, attempts, timeout=_LONG_TERM_CLEANUP_ATTEMPTS_TTL)
    if attempts >= _LONG_TERM_CLEANUP_MAX_ATTEMPTS:
        cache.set(
            _long_term_cleanup_giveup_key(risk_id),
            1,
            timeout=_LONG_TERM_CLEANUP_GIVEUP_TTL,
        )
        logger_celery.warning(
            "[SyncAutoResult] long-term cleanup give up risk_id=%s node_id=%s attempts=%s err=%s",
            risk_id,
            node_id,
            attempts,
            err,
        )
        return
    logger_celery.warning(
        "[SyncAutoResult] long-term cleanup failed risk_id=%s node_id=%s attempts=%s/%s err=%s",
        risk_id,
        node_id,
        attempts,
        _LONG_TERM_CLEANUP_MAX_ATTEMPTS,
        err,
    )


def _clear_long_term_cleanup_markers(risk_id: str, node_id: str) -> None:
    cache.delete(_long_term_cleanup_attempts_key(risk_id))
    cache.delete(_long_term_cleanup_giveup_key(risk_id))
    cache.delete(_long_term_revoked_key(risk_id))
    cache.delete(_sync_one_fail_key(node_id))


def _handle_sync_one_failure(
    node_id: str,
    *,
    failure_type: str = _SYNC_FAILURE_EXTERNAL_DATA,
    task_id: str = "",
    execution_round: Optional[int] = None,
) -> None:
    """仅对不可恢复外部错误、超期且当前轮次的存量风险执行简化清理（最多失败 3 次）。"""

    if not node_id or failure_type not in _LONG_TERM_CLEANUP_ERROR_TYPES:
        return
    retry_key = _sync_one_fail_key(node_id)
    try:
        retry_times = (cache.get(retry_key, default=0) or 0) + 1
        cache.set(retry_key, retry_times, timeout=_SYNC_ONE_FAIL_TTL)
        max_retry = max(int(settings.PROCESS_RISK_MAX_RETRY or 0), 1)
        if retry_times < max_retry:
            return
        trigger = (
            TicketNode.objects.filter(id=node_id)
            .only("id", "risk_id", "action", "status", "is_test", "timestamp")
            .first()
        )
        if (
            trigger is None
            or trigger.is_test
            or trigger.status != TicketNodeStatus.RUNNING
            or trigger.action != AutoProcess.__name__
        ):
            return
        risk_id = trigger.risk_id
        if cache.get(_long_term_cleanup_giveup_key(risk_id)):
            logger_celery.info(
                "[SyncAutoResult] long-term cleanup giveup skip risk_id=%s node_id=%s failure_type=%s",
                risk_id,
                node_id,
                failure_type,
            )
            return
        revoked_key = _long_term_revoked_key(risk_id)
        with transaction.atomic():
            # 统一锁顺序：先锁风险单再锁节点，与派单/重试/关单一致。
            current_risk = (
                Risk.objects.select_for_update().filter(risk_id=risk_id).only("risk_id", "status", "created_at").first()
            )
            if current_risk is None or current_risk.status != RiskStatus.AUTO_PROCESS:
                return
            locked_trigger = TicketNode.objects.select_for_update().filter(id=node_id).first()
            if (
                locked_trigger is None
                or locked_trigger.is_test
                or locked_trigger.status != TicketNodeStatus.RUNNING
                or locked_trigger.action != AutoProcess.__name__
            ):
                return
            current_history = current_risk.last_history
            if current_history is not None and getattr(current_history._state, "adding", True):
                current_history = None
            if current_history is None or current_history.id != locked_trigger.id:
                logger_celery.warning(
                    "[SyncAutoResult] long-term cleanup skip trigger not current flow risk_id=%s node_id=%s",
                    risk_id,
                    node_id,
                )
                return
            if execution_round is not None and _get_execution_round(locked_trigger) != execution_round:
                logger_celery.info(
                    "[SyncAutoResult] long-term cleanup skip stale round "
                    "risk_id=%s node_id=%s callback_round=%s current_round=%s",
                    risk_id,
                    node_id,
                    execution_round,
                    _get_execution_round(locked_trigger),
                )
                return
            one_year_ago = timezone.now() - datetime.timedelta(days=_RISK_LONG_TERM_CLOSE_DAYS)
            if current_risk.created_at > one_year_ago:
                return
            cutoff_ts = one_year_ago.timestamp()
            running_nodes = list(
                TicketNode.objects.select_for_update()
                .filter(
                    risk_id=risk_id,
                    is_test=False,
                    status=TicketNodeStatus.RUNNING,
                    action__in=[ForApprove.__name__, AutoProcess.__name__],
                )
                .order_by("id")
            )
            if any(node.action == ForApprove.__name__ for node in running_nodes):
                logger_celery.warning(
                    "[SyncAutoResult] long-term cleanup skip in-flight approval risk_id=%s node_id=%s",
                    risk_id,
                    node_id,
                )
                return
            auto_nodes = [node for node in running_nodes if node.action == AutoProcess.__name__]
            eligible_nodes = [node for node in auto_nodes if _is_long_term_eligible_auto_node(node, cutoff_ts)]
            if not eligible_nodes or len(eligible_nodes) != len(auto_nodes):
                logger_celery.warning(
                    "[SyncAutoResult] long-term cleanup skip newer execution "
                    "risk_id=%s node_id=%s total=%s eligible=%s",
                    risk_id,
                    node_id,
                    len(auto_nodes),
                    len(eligible_nodes),
                )
                return
            if locked_trigger.id not in {node.id for node in eligible_nodes}:
                logger_celery.warning(
                    "[SyncAutoResult] long-term cleanup skip trigger not eligible risk_id=%s node_id=%s",
                    risk_id,
                    node_id,
                )
                return
            revoked_marker = cache.get(revoked_key)
            try:
                with transaction.atomic():
                    terminal_states: dict[str, str] = {}
                    confirmed_missing_node_ids: set[str] = set()
                    if failure_type == _SYNC_FAILURE_TASK_NOT_FOUND:
                        if task_id:
                            confirmed_missing_node_ids = {
                                str(node.id)
                                for node in eligible_nodes
                                if str((node.process_result or {}).get("task", {}).get("task_id", "") or "")
                                == str(task_id)
                            }
                        if not confirmed_missing_node_ids:
                            confirmed_missing_node_ids = {str(locked_trigger.id)}
                    if isinstance(revoked_marker, dict):
                        terminal_states = revoked_marker.get("nodes", {}) or {}
                    else:
                        revoke_ok, terminal_states = _revoke_long_term_auto_process_nodes(
                            risk_id,
                            eligible_nodes,
                            confirmed_missing_node_ids=confirmed_missing_node_ids,
                        )
                        if not revoke_ok:
                            raise RuntimeError("long-term revoke failed")
                        cache.set(revoked_key, {"nodes": terminal_states}, timeout=_LONG_TERM_REVOKED_TTL)
                    _finish_long_term_nodes(eligible_nodes, terminal_states)
                    if current_risk.status != RiskStatus.CLOSED:
                        CloseRisk(
                            risk_id=risk_id,
                            operator=bk_resource_settings.PLATFORM_AUTH_ACCESS_USERNAME,
                        ).run(description=gettext("外部状态查询长期失败且风险/任务超过一年，系统自动关单"))
            except Exception as cleanup_err:  # NOCC:broad-except(清理失败回滚并计数，不转人工)
                _record_long_term_cleanup_failure(risk_id, node_id, cleanup_err)
                return
            _clear_long_term_cleanup_markers(risk_id, node_id)
            logger_celery.warning(
                "[SyncAutoResult] long-term cleanup closed risk_id=%s node_id=%s failure_type=%s failed_task_id=%s",
                risk_id,
                node_id,
                failure_type,
                task_id,
            )
    except Exception:  # NOCC:broad-except(失败兜底不能反过来阻断任务)
        logger_celery.exception("[SyncAutoResult] Handle failure error %s", node_id)


@celery_app.task(base=RiskFlowTask, queue="risk", time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
def sync_one_auto_result(node_id: str, sync_method: str = str(RiskStageSyncMethod.POLL)):
    """单节点状态同步：拉外部状态回写 TicketNode，节点已结束则推进风险流转。

    fan-out 补偿子任务与带 node_id 的直调路径（强制撤销等，task 直接调用即
    同步执行、返回时节点已回写）共用本函数；不加锁，select_for_update 已
    串行化回写，重复派发最多多拉一次状态。
    只回写节点、不做关单；关单由链式 process_one_risk 的 AutoProcess.post_process 承担。
    """

    try:
        with transaction.atomic():
            node = TicketNode.objects.select_for_update().get(id=node_id)
            trace_flow_node(node)
            approval_synced = False
            # 审批节点
            if node.action == ForApprove.__name__:
                ticket = node.process_result.get("ticket") or {}
                approval_synced = _sync_approve_node_status(node, ticket)
            # 自动处理套餐节点
            elif node.action == AutoProcess.__name__:
                task_id = node.process_result.get("task", {}).get("task_id", "")
                if task_id:
                    existing_status = (node.process_result or {}).get("status") or {}
                    try:
                        status = api.bk_sops.get_task_status(task_id=task_id, bk_biz_id=settings.DEFAULT_BK_BIZ_ID)
                    except Exception as err:
                        raise _SopsSyncQueryError(
                            err,
                            task_id=str(task_id),
                            execution_round=_get_execution_round(node),
                        ) from err
                    retry_grace_remaining = _retry_grace_remaining(node)
                    decision = resolve_sops_status_write_decision(node.process_result, existing_status, status)
                    if decision == SOP_STATUS_WRITE_CONFLICT:
                        logger_celery.warning(
                            "[SyncAutoResult] terminal conflict keep existing "
                            "node_id=%s task_id=%s existing=%s incoming=%s",
                            node_id,
                            task_id,
                            existing_status.get("state"),
                            status.get("state"),
                        )
                        return
                    if decision == SOP_STATUS_WRITE_RETRY_GRACE:
                        # 手动重试后 SOPS 可能仍返回上一轮的失败态；保护窗口内不落终态，
                        # 由延迟复核和周期同步拿到本轮结果。
                        node.last_synced_at = timezone.now()
                        node.save(update_fields=["last_synced_at"])
                        logger_celery.info(
                            "[SyncAutoResult] retry grace skip stale failure node_id=%s task_id=%s remaining=%s",
                            node_id,
                            task_id,
                            retry_grace_remaining,
                        )
                        cache.delete(_sync_one_fail_key(node_id))
                        _schedule_retry_grace_recheck(node_id, _get_execution_round(node), retry_grace_remaining)
                        return
                    if decision == SOP_STATUS_WRITE_TERMINAL_KEEP:
                        node.status = TicketNodeStatus.FINISHED
                    elif decision == SOP_STATUS_WRITE_APPLY:
                        _apply_auto_process_status(node, status, task_id=task_id)
                        node.status = (
                            TicketNodeStatus.FINISHED
                            if node.process_result["status"]["state"]
                            in [
                                SOPSTaskStatus.EXPIRED,
                                SOPSTaskStatus.FINISHED,
                                SOPSTaskStatus.FAILED,
                                SOPSTaskStatus.REVOKED,
                            ]
                            else TicketNodeStatus.RUNNING
                        )
                else:
                    node.status = TicketNodeStatus.FINISHED
            # 其他节点只需要判断不为最后一个，则关闭
            # 或 该风险单已关闭，则关闭
            else:
                last_node = (
                    TicketNode.objects.filter(risk_id=node.risk_id, is_test=False).order_by("-timestamp").first()
                )
                risk = Risk.objects.filter(risk_id=node.risk_id).first()
                if (last_node and last_node.timestamp > node.timestamp) or (risk and risk.status == RiskStatus.CLOSED):
                    node.status = TicketNodeStatus.FINISHED
            node.last_synced_at = timezone.now()
            node.save(update_fields=["process_result", "status", "duration", "sops_start_time", "last_synced_at"])
            if (
                node.action == AutoProcess.__name__
                and node.status == TicketNodeStatus.FINISHED
                and _is_sops_terminal_state((node.process_result.get("status") or {}).get("state"))
            ):
                record_confirmation(node.pk, node.last_synced_at, sync_method)
            if approval_synced:
                record_approval_result(node, sync_method)
            if (
                node.action == AutoProcess.__name__
                and (node.process_result.get("status") or {}).get("state") == SOPSTaskStatus.FAILED
            ):
                mark_flow_outcome("execution_failed")
            cache.delete(_sync_one_fail_key(node_id))
    except _SopsSyncQueryError as query_err:
        mark_flow_outcome("sync_failed")
        _record_sync_failure(node)
        original_err = query_err.original
        failure_type = _classify_sops_sync_error(original_err)
        _log_sops_sync_error(node_id, query_err.task_id, original_err, failure_type)
        if failure_type in _LONG_TERM_CLEANUP_ERROR_TYPES:
            _handle_sync_one_failure(
                node_id,
                failure_type=failure_type,
                task_id=query_err.task_id,
                execution_round=query_err.execution_round,
            )
        return
    except Exception as err:  # NOCC:broad-except(本地异常只记录，不计入外部长期失败)
        mark_flow_outcome("failed")
        logger_celery.exception("[SyncAutoResult] Local error %s %s", node_id, err)
        return
    # 回写后 delay 链式 process_one_risk：审批通过→同链建任务、套餐结束→同链关单或转人工。
    # 测试单只回写执行记录，不驱动真实风险流转。
    if (
        not node.is_test
        and node.action in (ForApprove.__name__, AutoProcess.__name__)
        and node.status == TicketNodeStatus.FINISHED
    ):
        process_one_risk.delay(risk_id=node.risk_id, trigger_node_id=str(node.id))


_RETRY_CALLBACK_GRACE_SECONDS = 30
_RETRY_GRACE_RECHECK_PREFIX = "risk:callback:retry_grace_recheck:"


def _is_sops_terminal_state(state: Optional[str]) -> bool:
    return state in SOPSTaskStatus.get_finished_status()


def _get_execution_round(node: TicketNode) -> int:
    return get_execution_round(node.process_result)


def _retry_grace_remaining(node: TicketNode) -> int:
    return get_retry_grace_remaining(node.process_result, grace_seconds=_RETRY_CALLBACK_GRACE_SECONDS)


def _schedule_retry_grace_recheck(node_id: str, execution_round: int, remaining: int) -> None:
    key = f"{_RETRY_GRACE_RECHECK_PREFIX}{node_id}:{execution_round}"
    if not cache.add(key, 1, timeout=max(_RETRY_CALLBACK_GRACE_SECONDS * 2, remaining + 1)):
        return
    try:
        sync_one_auto_result.apply_async(
            kwargs={"node_id": str(node_id)},
            countdown=max(remaining, 1),
        )
    except Exception:  # NOCC:broad-except(重试保护窗口复核投递失败由周期同步兜底)
        cache.delete(key)
        logger_celery.exception("[SopsTaskCallback] Schedule retry grace recheck failed node_id=%s", node_id)


def _apply_callback_terminal(node: TicketNode, callback_success: bool) -> None:
    node.process_result = node.process_result or {}
    existing_status = node.process_result.get("status") or {}
    status = dict(existing_status) if isinstance(existing_status, dict) else {}
    if not _is_sops_terminal_state(status.get("state")):
        status["state"] = SOPSTaskStatus.FINISHED.value if callback_success else SOPSTaskStatus.FAILED.value
    node.process_result["status"] = status
    # 新一次回调落终态时先清理旧失败提示，失败详情由后续详情补查回填。
    node.process_result.pop("failure_hint", None)
    node.status = TicketNodeStatus.FINISHED
    node.last_synced_at = timezone.now()
    node.save(update_fields=["process_result", "status", "last_synced_at"])
    record_confirmation(node.pk, node.last_synced_at, str(RiskStageSyncMethod.CALLBACK))


def _schedule_callback_detail_refresh(node_id: str, retry: int) -> None:
    """回调已推进流转后，延迟补一次任务详情；短重试，不阻塞关单/转人工。"""

    if retry >= len(_DETAIL_RETRY_DELAYS):
        return
    try:
        refresh_auto_process_detail.apply_async(
            kwargs={"node_id": str(node_id), "retry": retry},
            countdown=_DETAIL_RETRY_DELAYS[retry],
        )
    except Exception:  # NOCC:broad-except(补详情投递失败不影响已完成的关单/转人工)
        logger_celery.exception("[SopsTaskCallback] Schedule detail refresh failed node_id=%s", node_id)


@celery_app.task(base=RiskFlowTask, queue="risk", time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
def apply_sops_task_callback(node_id: str, callback_success: bool, execution_round: Optional[int] = None):
    """应用 SOPS 回调结果：首轮/成功回调落终态；重试后的失败回调先回源确认，避免旧回调污染新轮次。"""

    needs_source_check = False
    task_id = ""
    current_round = 1
    is_test = False
    risk_id = ""
    try:
        with transaction.atomic():
            node = TicketNode.objects.select_for_update().get(id=node_id)
            trace_flow_node(node)
            if node.action != AutoProcess.__name__:
                return
            current_round = _get_execution_round(node)
            if execution_round is not None and execution_round != current_round:
                logger_celery.info(
                    "[SopsTaskCallback] stale round callback ignored node_id=%s callback_round=%s current_round=%s",
                    node_id,
                    execution_round,
                    current_round,
                )
                return
            existing_status = (node.process_result or {}).get("status") or {}
            if node.status == TicketNodeStatus.FINISHED and _is_sops_terminal_state(existing_status.get("state")):
                return
            needs_source_check = not callback_success and (current_round > 1 or execution_round is None)
            if needs_source_check:
                task_id = str((node.process_result or {}).get("task", {}).get("task_id", "") or "")
                if not task_id:
                    needs_source_check = False
            if not needs_source_check:
                _apply_callback_terminal(node, callback_success)
                is_test = node.is_test
                risk_id = node.risk_id
    except Exception as err:  # NOCC:broad-except(回调落库失败交由周期补偿)
        mark_flow_outcome("failed")
        logger_celery.exception("[SopsTaskCallback] Apply callback result error %s %s", node_id, err)
        return
    if not needs_source_check:
        if not callback_success:
            mark_flow_outcome("execution_failed")
        # 详情异步补全，不阻塞关单/转人工。
        _schedule_callback_detail_refresh(node_id, 0)
        if not is_test:
            process_one_risk.delay(risk_id=risk_id, trigger_node_id=str(node_id))
        return

    try:
        status = api.bk_sops.get_task_status(task_id=task_id, bk_biz_id=settings.DEFAULT_BK_BIZ_ID)
    except Exception as err:  # NOCC:broad-except(回源失败不落失败终态，交给周期同步兜底)
        mark_flow_outcome("sync_failed")
        logger_celery.exception(
            "[SopsTaskCallback] Source check failed node_id=%s task_id=%s err=%s",
            node_id,
            task_id,
            err,
        )
        return
    if not isinstance(status, dict):
        status = {}
    deferred_remaining = 0
    try:
        with transaction.atomic():
            node = TicketNode.objects.select_for_update().get(id=node_id)
            if node.action != AutoProcess.__name__:
                return
            if _get_execution_round(node) != current_round:
                logger_celery.info(
                    "[SopsTaskCallback] stale round after source check ignored node_id=%s callback_round=%s",
                    node_id,
                    current_round,
                )
                return
            existing_status = (node.process_result or {}).get("status") or {}
            if node.status == TicketNodeStatus.FINISHED and _is_sops_terminal_state(existing_status.get("state")):
                return
            state = status.get("state")
            if not _is_sops_terminal_state(state):
                logger_celery.info(
                    "[SopsTaskCallback] stale failure callback ignored, source state=%s node_id=%s task_id=%s",
                    state,
                    node_id,
                    task_id,
                )
                return
            if state in SOPSTaskStatus.get_failed_status():
                deferred_remaining = _retry_grace_remaining(node)
            if deferred_remaining:
                logger_celery.info(
                    "[SopsTaskCallback] retry grace defer failure node_id=%s task_id=%s remaining=%s",
                    node_id,
                    task_id,
                    deferred_remaining,
                )
            else:
                _apply_auto_process_status(node, status, task_id=task_id)
                node.status = TicketNodeStatus.FINISHED
                node.last_synced_at = timezone.now()
                node.save(update_fields=["process_result", "status", "duration", "sops_start_time", "last_synced_at"])
                is_test = node.is_test
                risk_id = node.risk_id
                record_confirmation(node.pk, node.last_synced_at, str(RiskStageSyncMethod.CALLBACK))
                if state == SOPSTaskStatus.FAILED:
                    mark_flow_outcome("execution_failed")
    except Exception as err:  # NOCC:broad-except(回源结果落库失败不写失败终态)
        mark_flow_outcome("failed")
        logger_celery.exception("[SopsTaskCallback] Apply source result error %s %s", node_id, err)
        return
    if deferred_remaining:
        _schedule_retry_grace_recheck(node_id, current_round, deferred_remaining)
        return
    if not is_test:
        process_one_risk.delay(risk_id=risk_id, trigger_node_id=str(node_id))


@celery_app.task(base=RiskFlowTask, queue="risk", time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
def refresh_auto_process_detail(node_id: str, retry: int = 0):
    """回调后的详情补偿：只回填 status 详情/耗时/开始时间/failure_hint，不推进流转。"""

    next_retry = None
    try:
        with transaction.atomic():
            node = TicketNode.objects.select_for_update().get(id=node_id)
            trace_flow_node(node)
            if node.action != AutoProcess.__name__:
                return
            if node.status != TicketNodeStatus.FINISHED or not _is_sops_terminal_state(
                ((node.process_result or {}).get("status") or {}).get("state")
            ):
                # 节点已被手动重试重置为 RUNNING 时，旧回调遗留的详情刷新不能覆盖新状态。
                return
            task_id = str((node.process_result or {}).get("task", {}).get("task_id", "") or "")
            if not task_id:
                return
            try:
                status = api.bk_sops.get_task_status(task_id=task_id, bk_biz_id=settings.DEFAULT_BK_BIZ_ID)
            except Exception:
                mark_flow_outcome("sync_failed")
                raise
            existing_status = (node.process_result or {}).get("status") or {}
            decision = resolve_sops_status_write_decision(node.process_result, existing_status, status)
            if decision == SOP_STATUS_WRITE_APPLY and status.get("state") in SOPSTaskStatus.get_finished_status():
                _apply_auto_process_status(node, status, task_id=task_id)
                node.last_synced_at = timezone.now()
                node.save(update_fields=["process_result", "duration", "sops_start_time", "last_synced_at"])
            else:
                if decision == SOP_STATUS_WRITE_CONFLICT:
                    logger_celery.warning(
                        "[SopsTaskCallback] detail terminal conflict skip "
                        "node_id=%s task_id=%s existing=%s incoming=%s",
                        node_id,
                        task_id,
                        existing_status.get("state"),
                        status.get("state"),
                    )
                if retry + 1 < len(_DETAIL_RETRY_DELAYS):
                    next_retry = retry + 1
    except Exception as err:  # NOCC:broad-except(补详情失败不影响已关单/转人工)
        logger_celery.exception("[SopsTaskCallback] Refresh detail error %s %s", node_id, err)
        if retry + 1 < len(_DETAIL_RETRY_DELAYS):
            _schedule_callback_detail_refresh(node_id, retry + 1)
        return
    if next_retry is not None:
        _schedule_callback_detail_refresh(node_id, next_retry)


@periodic_task(
    # 给跨午夜结束的任务留出回调宽限期和轮询补查时间。
    run_every=crontab(minute=0, hour=1),
    queue="risk",
    time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT,
)
@lock(lock_name="celery:report_risk_stage_timings")
def report_risk_stage_timings():
    """上报昨日统计，并重算最近补齐详情的历史日期。"""
    if not RiskStageTimingMetric().is_configured:
        return
    with RiskFlowBatch("stage_timing") as batch:
        day = timezone.localdate() - datetime.timedelta(days=1)
        start, stop = day_start(day), day_start(day + datetime.timedelta(days=1))
        strategies = stage_candidates(start, stop).order_by().values_list("strategy_id", flat=True).distinct()
        for strategy_id in strategies:
            _report_stage_day(batch, strategy_id, day)
        for affected_day, strategy_id in late_stage_days(start, stop):
            _report_stage_day(batch, strategy_id, affected_day)


def _report_stage_day(batch, strategy_id, day):
    rows = summary(strategy_id, day, day)
    timestamp = int(timezone.now().timestamp() * 1000)
    records = [
        {
            "dimension": {
                "strategy_id": strategy_id,
                "stat_date": day.isoformat(),
                "stage": row["stage"],
                "sync_method": row.get("sync_method", ""),
            },
            "metrics": {
                "risk_stage_duration_count": row["count"],
                **{f"risk_stage_duration_{p}_seconds": row[p] for p in ("p50", "p90", "p95", "p99")},
            },
            "timestamp": timestamp,
        }
        for row in rows
        if row["count"]
    ]
    if not records:
        return
    if not batch.send(RiskStageTimingMetric(records=records), "risk_stage_duration_count", attempts=3):
        logger_celery.error(
            "[ReportRiskStageTimings] metric report failed, day=%s, strategy_id=%s, attempts=3",
            day,
            strategy_id,
        )


@periodic_task(
    run_every=crontab(minute=settings.SYNC_AUTO_RESULT_PERIODIC_TASK_MINUTE),
    queue="risk",
    time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT,
)
@lock(lock_name="celery:report_risk_flow_anomalies")
def report_risk_flow_anomalies():
    """独立扫描当前存量，避免同步任务只扫描 RUNNING 而漏掉已确认终态的节点。"""
    if not RiskFlowAnomalyMetric().is_configured:
        return
    with RiskFlowBatch("flow_anomaly") as batch:
        batch.send(RiskFlowAnomalyMetric(records=_flow_anomaly_records()), "risk_flow_anomaly_node_count")
    try:
        flush_task_metrics()
    except Exception:  # NOCC:broad-except(任务指标上报失败不影响异常存量)
        logger_celery.exception("[RiskFlowTask] Failed to flush task metrics")


def _flow_anomaly_records():
    stale_at = timezone.now() - datetime.timedelta(seconds=_CALLBACK_RECONCILE_STALE_SECONDS)
    formal_risks = Risk.objects.filter(strategy__is_formal=True)
    active = formal_risks.filter(status__in=[RiskStatus.FOR_APPROVE, RiskStatus.AUTO_PROCESS])
    task_nodes = TicketNode.objects.filter(is_test=False, action__in=[ForApprove.__name__, AutoProcess.__name__])
    running = (
        task_nodes.filter(risk_id__in=active.values("risk_id"), status=TicketNodeStatus.RUNNING)
        .only("risk_id", "timestamp", "last_synced_at")
        .iterator()
    )
    failed, stale = [], []
    while batch := list(islice(running, 200)):
        failures = cache.get_many([_sync_streak_key(node) for node in batch])
        for node in batch:
            if failures.get(_sync_streak_key(node), 0) >= 2:
                failed.append((node.risk_id, node.pk))
            last_sync = node.last_synced_at.timestamp() if node.last_synced_at else node.timestamp
            if last_sync <= stale_at.timestamp():
                stale.append((node.risk_id, node.pk))

    # 与流转任务按 timestamp、id 取最新节点的顺序一致，避免为每张风险单反复排序查找最新节点。
    newer_nodes = task_nodes.filter(risk_id=OuterRef("risk_id")).filter(
        Q(timestamp__gt=OuterRef("timestamp")) | Q(timestamp=OuterRef("timestamp"), id__gt=OuterRef("id"))
    )
    # 仅统计外部终态，排除缺失工单或任务 ID 时本地强制结束的节点。
    pending_nodes = (
        TicketNode.objects.filter(is_test=False, status=TicketNodeStatus.FINISHED)
        .filter(
            Q(
                action=ForApprove.__name__,
                risk_id__in=formal_risks.filter(status=RiskStatus.FOR_APPROVE).values("risk_id"),
                process_result__status__current_status__in=TicketStatus.get_finished_status(),
            )
            | Q(
                action=AutoProcess.__name__,
                risk_id__in=formal_risks.filter(status=RiskStatus.AUTO_PROCESS).values("risk_id"),
                process_result__status__state__in=SOPSTaskStatus.get_finished_status(),
            )
        )
        .filter(~Exists(newer_nodes))
        .order_by()
        .values_list("risk_id", "id")
    )
    records = []
    for reason, nodes in (("sync_failed", failed), ("sync_stale", stale), ("flow_pending", list(pending_nodes))):
        for chunk in data_chunks(nodes, 100):
            details = ", ".join(f"risk_id={risk_id} node_id={node_id}" for risk_id, node_id in chunk)
            logger_celery.info("[RiskFlowAnomaly] reason=%s %s", reason, details)
        records.append(
            {
                "dimension": {"reason": reason},
                "metrics": {
                    "risk_flow_anomaly_node_count": len(nodes),
                    "risk_flow_anomaly_risk_count": len({risk_id for risk_id, _ in nodes}),
                },
            }
        )
    return records


@periodic_task(
    run_every=crontab(minute=settings.SYNC_AUTO_RESULT_PERIODIC_TASK_MINUTE),
    queue="risk",
    time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT,
)
@lock(
    lock_name="celery:sync_auto_result",
    load_lock_name=lambda **kwargs: f"celery:sync_auto_result:{kwargs['node_id']}"
    if kwargs.get("node_id")
    else "celery:sync_auto_result",
)
def sync_auto_result(node_id: str = None):
    """同步处理节点状态

    带 node_id：同步直调（强制撤销等请求线程路径），task 直接调用即同步执行，
    返回时节点已回写；
    不带 node_id：只做候选分发（fan-out），逐节点匀速派发子任务，父任务不调外部 HTTP。

    扇出按速率 + 抖动铺开：避免一个 tick 内把上千个 get_task_status 同时打到 SOPS，
    削掉瞬时并发峰值（降频已完成，单轮铺开时长需小于调度周期）。
    """

    if node_id:
        sync_one_auto_result(node_id=node_id, sync_method=str(RiskStageSyncMethod.DIRECT))
        return

    # 无 node_id 时收窄候选集：只有审批/套餐节点需要跟外部系统（ITSM/SOPS）同步状态，
    # 其余节点（NewRisk/转单/记经验等）按设计长期保持 running，进补偿只会拖垮本任务。
    # 回调已成为正常路径：无回调 token 的存量/V3 节点继续轮询；有回调 token 的节点只在超过宽限期未同步时对账。
    # 不设每轮派发上限，避免长期 running 节点重复占名额导致其他候选漏轮；
    # 清掉默认排序并按 id 流式读取，避免全量排序和一次性加载。
    now = timezone.now()
    stale_dt = now - datetime.timedelta(seconds=_CALLBACK_RECONCILE_STALE_SECONDS)
    stale_ts = stale_dt.timestamp()
    node_ids = (
        TicketNode.objects.filter(
            status=TicketNodeStatus.RUNNING,
            action__in=[ForApprove.__name__, AutoProcess.__name__],
        )
        .filter(
            Q(callback_token="")
            | Q(last_synced_at__lte=stale_dt)
            | Q(last_synced_at__isnull=True, timestamp__lte=stale_ts)
        )
        .order_by()
        .values_list("id", flat=True)
    )
    # 自适应速率：按候选数在排空窗口内铺开，避免固定速率在候选多时排不完、候选少时空转。
    total = node_ids.count()
    rate = _resolve_fanout_rate(total)
    jitter = max(float(settings.SOPS_SYNC_FANOUT_JITTER or 0), 0.0)
    for index, current_node_id in enumerate(node_ids.iterator()):
        sync_one_auto_result.apply_async(
            kwargs={"node_id": current_node_id},
            countdown=index / rate + random.uniform(0, jitter),
        )


def _build_risk_query_from_prompt_params(prompt_params: dict) -> Q:
    """
    根据报告的 prompt_params（前端传入的风险过滤条件）构建 Risk ORM 查询条件。

    prompt_params 的键与 ListRiskRequestSerializer 的字段一致，
    此处仅处理常用的过滤字段，不涉及分页、排序等非查询参数。
    """
    q = Q()
    if not prompt_params:
        return q

    # risk_id 精确匹配
    if prompt_params.get("risk_id"):
        risk_ids = [i.strip() for i in str(prompt_params["risk_id"]).split(",") if i.strip()]
        if risk_ids:
            q &= Q(risk_id__in=risk_ids)

    # 时间范围
    if prompt_params.get("start_time"):
        q &= Q(event_time__gte=prompt_params["start_time"])
    if prompt_params.get("end_time"):
        q &= Q(event_time__lt=prompt_params["end_time"])

    # operator 模糊匹配
    if prompt_params.get("operator"):
        q &= Q(operator__contains=prompt_params["operator"])

    # strategy_id
    if prompt_params.get("strategy_id"):
        strategy_ids = [i.strip() for i in str(prompt_params["strategy_id"]).split(",") if i.strip()]
        if strategy_ids:
            q &= Q(strategy_id__in=strategy_ids)

    # status -> display_status
    if prompt_params.get("status"):
        statuses = [i.strip() for i in str(prompt_params["status"]).split(",") if i.strip()]
        if statuses:
            q &= Q(display_status__in=statuses)

    # current_operator 模糊匹配
    if prompt_params.get("current_operator"):
        q &= Q(current_operator__contains=prompt_params["current_operator"])

    # event_type 模糊匹配
    if prompt_params.get("event_type"):
        q &= Q(event_type__contains=prompt_params["event_type"])

    # risk_level
    if prompt_params.get("risk_level"):
        levels = [i.strip() for i in str(prompt_params["risk_level"]).split(",") if i.strip()]
        if levels:
            q &= Q(risk_level__in=levels)

    return q


def _build_analyse_report_error_info(
    exc: Exception, current_retries: int, max_retries: int | None
) -> AnalyseReportErrorInfo:
    return AnalyseReportErrorInfo(
        error_type=exc.__class__.__name__,
        error_message=str(exc),
        retry_count=current_retries,
        max_retries=max_retries,
    )


def _build_analyse_report_extra_info(
    started_at: datetime.datetime,
    ended_at: datetime.datetime | None = None,
    agent_request: AnalyseReportAgentRequestInfo | None = None,
    error: AnalyseReportErrorInfo | None = None,
) -> dict:
    return AnalyseReportExtraInfo.build(
        started_at=started_at,
        ended_at=ended_at,
        agent_request=agent_request,
        error=error,
    ).model_dump(exclude_none=True)


def _update_analyse_report_extra_info(report, extra_info: dict) -> None:
    report.extra_info = extra_info
    report.__class__.objects.filter(report_id=report.report_id).update(extra_info=extra_info)


class AnalyseReportAIAgentTask(AIAgentTask):
    """批量分析限流预算耗尽时写入报告失败终态。"""

    def on_agent_rate_limit_exhausted(self, *, error: AgentRateLimited, args: tuple, kwargs: dict) -> None:
        report_id = kwargs.get("report_id") if "report_id" in kwargs else args[0]
        report = AnalyseReport.objects.get(report_id=report_id)
        now = timezone.now()
        previous = AnalyseReportExtraInfo.model_validate(report.extra_info)
        started_at = datetime.datetime.fromisoformat(previous.execution.started_at)
        report.status = AnalyseReportStatus.FAILED
        report.extra_info = _build_analyse_report_extra_info(
            started_at=started_at,
            ended_at=now,
            agent_request=previous.agent_request,
            error=_build_analyse_report_error_info(
                error,
                int(getattr(self.request, "retries", 0) or 0),
                int(settings.AI_AGENT_TASK_MAX_RETRIES),
            ),
        )
        report.save(update_fields=["status", "extra_info", "updated_at"])


class AnalyseReportTitleAIAgentTask(AIAgentTask):
    """标题限流预算耗尽时释放生成中标记。"""

    def on_agent_rate_limit_exhausted(self, *, error: AgentRateLimited, args: tuple, kwargs: dict) -> None:
        report_id = kwargs.get("report_id") if "report_id" in kwargs else args[0]
        AnalyseReport.objects.filter(report_id=report_id).update(title_generating=False, updated_at=timezone.now())


@celery_app.task(
    bind=True,
    base=AnalyseReportAIAgentTask,
    queue=AIWorkloadQueue.DEFAULT,
    time_limit=settings.ANALYSE_REPORT_TIME_LIMIT,
    max_retries=2,
    acks_late=True,
)
def generate_analyse_report(self, report_id: int):
    """
    异步生成AI分析报告

    直接将分析要求作为 prompt 传递给 Analyse Agent，
    sub_agent 配置已在 agent 服务中预配置，无需从调用端传入。
    """
    from services.web.risk.constants import AnalyseReportStatus
    from services.web.risk.models import AnalyseReport

    report = AnalyseReport.objects.get(report_id=report_id)
    metric_started_at = time.perf_counter()
    with start_observation_span(
        "risk.analyse_report.generate",
        attributes={
            "bk_audit.service": "risk",
            "bk_audit.operation": "generate_analyse_report",
            "bk_audit.report.id": report.report_id,
            "bk_audit.report.type": report.report_type,
            "bk_audit.report.risk_count": report.risk_count,
            "bk_audit.report.has_scenario": bool(report.scenario_id),
        },
    ) as span:
        started_at = timezone.now()
        agent_request = None
        _update_analyse_report_extra_info(report, _build_analyse_report_extra_info(started_at=started_at))

        try:
            # 1. 构造分析要求 prompt
            scenario = report.scenario
            if scenario:
                # 内置场景：使用场景配置的 system_prompt 作为分析要求前缀
                analysis_request = scenario.system_prompt
            else:
                # 自定义分析：使用用户自定义描述
                analysis_request = report.custom_prompt or "请使用风险查询条件查询风险详细数据生成分析报告。"

            # prompt_params 仅用于后端筛选并绑定报告风险；Agent 只接收报告参数配置。
            agent_input = {
                "报告ID": report.report_id,
                "报告标题": report.title,
                "报告类型": report.report_type,
                "场景标识": scenario.scenario_key if scenario else "",
                "分析要求": analysis_request,
                "已绑定风险数量": report.risk_count,
            }
            chat_user = report.created_by or "admin"
            execute_kwargs = {"stream": True}
            agent_request = AnalyseReportAgentRequestInfo(
                user=chat_user,
                input=agent_input,
                execute_kwargs=execute_kwargs,
            )
            _update_analyse_report_extra_info(
                report,
                _build_analyse_report_extra_info(
                    started_at=started_at,
                    agent_request=agent_request,
                ),
            )

            # 2. 调用 Analyse Agent API（sub_agent 配置在 agent 服务中已预配置）
            with start_observation_span(
                "risk.analyse_report.call_ai_agent",
                attributes={
                    "bk_audit.service": "risk",
                    "bk_audit.operation": "generate_analyse_report",
                    "bk_audit.stage": "call_ai_agent",
                    "bk_audit.report.type": report.report_type,
                    "bk_audit.report.risk_count": report.risk_count,
                },
            ):
                result = api.bk_plugins_ai_audit_analyse.chat_completion(
                    user=chat_user,
                    input=json.dumps(agent_input, ensure_ascii=False),
                    execute_kwargs=execute_kwargs,
                )
            result = _validate_analyse_report_content(result, report.report_id)
            set_span_attributes(span, {"bk_audit.report.content_size": len(result or "")})

            # 3. 更新报告
            with start_observation_span(
                "risk.analyse_report.save_result",
                attributes={
                    "bk_audit.service": "risk",
                    "bk_audit.operation": "generate_analyse_report",
                    "bk_audit.stage": "save_result",
                    "bk_audit.report.type": report.report_type,
                },
            ):
                report.content = result
                report.status = AnalyseReportStatus.SUCCESS
                report.extra_info = _build_analyse_report_extra_info(
                    started_at=started_at,
                    ended_at=timezone.now(),
                    agent_request=agent_request,
                )
                report.save(update_fields=["content", "status", "extra_info", "updated_at"])

            report_observation_metric(
                name="risk.analyse_report.generate",
                started_at=metric_started_at,
                status=OBSERVATION_METRIC_STATUS_SUCCESS,
                dimensions={
                    "service": "risk",
                    "operation": "generate_analyse_report",
                    "report_type": report.report_type,
                    "has_scenario": bool(report.scenario_id),
                    "business_status": AnalyseReportStatus.SUCCESS,
                },
            )
            return {"report_id": report.report_id}

        except AgentRateLimited:
            raise
        except Exception as exc:
            max_retries = self.max_retries
            current_retries = getattr(self.request, "retries", 0)
            set_span_attributes(span, {"bk_audit.retry.current": current_retries, "bk_audit.retry.max": max_retries})
            if max_retries is not None and current_retries >= max_retries:
                report.status = AnalyseReportStatus.FAILED
                report.extra_info = _build_analyse_report_extra_info(
                    started_at=started_at,
                    ended_at=timezone.now(),
                    agent_request=agent_request,
                    error=_build_analyse_report_error_info(exc, current_retries, max_retries),
                )
                report.save(update_fields=["status", "extra_info", "updated_at"])
                logger_celery.error(
                    "[GenerateAnalyseReport] Max retries reached report_id=%s retries=%s max_retries=%s",
                    report_id,
                    current_retries,
                    max_retries,
                    exc_info=(type(exc), exc, exc.__traceback__),
                )
                report_observation_metric(
                    name="risk.analyse_report.generate",
                    started_at=metric_started_at,
                    status=OBSERVATION_METRIC_STATUS_ERROR,
                    error_type=exc.__class__.__name__,
                    dimensions={
                        "service": "risk",
                        "operation": "generate_analyse_report",
                        "report_type": report.report_type,
                        "has_scenario": bool(report.scenario_id),
                        "business_status": AnalyseReportStatus.FAILED,
                    },
                )
                AnalyseReportGenerateFailedEvent(
                    target=str(report.report_id),
                    context={
                        "report_type": report.report_type,
                        "has_scenario": bool(report.scenario_id),
                        "error_type": exc.__class__.__name__,
                    },
                    extra={"report_id": report.report_id, "error": str(exc)},
                ).async_report()
                raise
            logger_celery.warning(
                "[GenerateAnalyseReport] Retrying report_id=%s retries=%s max_retries=%s countdown=%s error=%s",
                report_id,
                current_retries,
                max_retries,
                60,
                exc,
                exc_info=True,
            )
            raise self.retry(exc=exc, countdown=60)


def _normalize_analyse_report_ai_title(raw_title: Any, max_length: int) -> str:
    """清洗并截断 AI 返回的标题。"""
    title = str(raw_title or "").strip()
    title = title.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    title = title.strip("\"'“”‘’")
    title = " ".join(title.split())
    title = title[:max_length]
    if not title:
        raise AnalyseReportTitleGenerationError()
    return title


@celery_app.task(
    bind=True,
    base=AnalyseReportTitleAIAgentTask,
    queue=AIWorkloadQueue.DEFAULT,
    time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT,
    acks_late=True,
)
def generate_analyse_report_title(self, report_id: int) -> dict[str, Any]:
    """异步生成 AI 分析报告标题"""
    from services.web.risk.models import AnalyseReport

    report = AnalyseReport.objects.get(report_id=report_id)
    current_task_id = getattr(self.request, "id", "")
    title_task_id = report.title_task_id
    if not report.title_generating or not title_task_id:
        return {"report_id": report_id, "skipped": True}
    if title_task_id and current_task_id and title_task_id != current_task_id:
        logger_celery.warning(
            "[GenerateAnalyseReportTitle] Skip stale task report_id=%s task_id=%s",
            report_id,
            current_task_id,
        )
        return {"report_id": report_id, "skipped": True}

    try:
        input_text = f'用户自定义分析描述: "{report.custom_prompt or ""}"'
        result = api.bk_plugins_ai_agent.chat_completion(
            agent_code=AIAgentCode.ALS_TITLE_SUM,
            user=report.created_by or "admin",
            input=input_text,
            chat_history=[],
            execute_kwargs={"stream": False},
        )
        title = _normalize_analyse_report_ai_title(result, settings.ANALYSE_REPORT_AI_TITLE_MAX_LENGTH)
        updated = AnalyseReport.objects.filter(
            report_id=report_id,
            title_generating=True,
            title_task_id=title_task_id,
        ).update(title=title, title_generating=False, updated_at=timezone.now())
        if updated:
            report.title = title
            report.title_generating = False
        return {"report_id": report_id, "title": report.title, "updated": updated}
    except AgentRateLimited:
        raise
    except Exception:
        AnalyseReport.objects.filter(
            report_id=report_id,
            title_generating=True,
            title_task_id=title_task_id,
        ).update(title_generating=False, updated_at=timezone.now())
        raise


@celery_app.task(
    base=AIAgentTask,
    queue=AIWorkloadQueue.DEFAULT,
    acks_late=True,
    time_limit=settings.RENDER_TASK_TIMEOUT,
)
def render_ai_variable(risk_id: str, ai_variables: list[dict]) -> dict[str, Any]:
    """Celery任务：渲染 AI 变量

    用于「AI 智能体预览」接口，单独预览 AI 变量的输出

    Args:
        risk_id: 风险ID
        ai_variables: AI 变量配置列表，格式：
            [
                {"name": "ai.risk_summary", "prompt_template": "..."},
                {"name": "ai.suggestion", "prompt_template": "..."}
            ]

    Returns:
        {
            "ai": {
                "risk_summary": "AI 生成的风险摘要...",
                "suggestion": "AI 生成的建议..."
            }
        }
    """
    try:
        # 获取风险实例
        _ = Risk.objects.get(risk_id=risk_id)

        # 构建 AI Provider
        ai_provider = AIProvider(
            context={"risk_id": risk_id},
            ai_variables_config=ai_variables,
            enable_cache=True,
            enable_agent_rate_limit=True,
        )

        # 执行 AI 调用，收集结果
        ai_results = {}
        for var_config in ai_variables:
            var_name = var_config["name"]
            # 提取变量名（去掉 ai. 前缀）
            field_name = var_name.replace("ai.", "") if var_name.startswith("ai.") else var_name

            try:
                result = ai_provider.get(name=var_name)
                if result:
                    result = render_ai_markdown(result)
                ai_results[field_name] = result
            except AgentRateLimited:
                # 交给 AIAgentTask 统一延迟重试，避免把限流响应伪装成变量渲染成功。
                raise
            except Exception as e:
                logger_celery.exception("[RenderAIVariable] Failed to get AI variable %s: %s", var_name, e)
                ai_results[field_name] = f"[Error: {e}]"

        return {"ai": ai_results}

    except Risk.DoesNotExist:
        logger_celery.error("[RenderAIVariable] Risk not found: %s", risk_id)
        raise ValueError(f"风险单不存在: {risk_id}")
    except Exception as e:
        logger_celery.exception("[RenderAIVariable] Failed to render AI variables: %s", e)
        raise


@periodic_task(run_every=crontab(minute="*/10"), time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:sync_risk_whitelist_approval")
def sync_risk_whitelist_approval():
    """回调没有写成终态时，查待审批白名单的工单日志并回写状态。"""

    from services.web.risk.whitelist.service import sync_pending_whitelists

    sync_pending_whitelists()


@periodic_task(run_every=crontab(minute="*/10"), time_limit=settings.DEFAULT_CACHE_LOCK_TIMEOUT)
@lock(lock_name="celery:expire_risk_whitelists")
def expire_risk_whitelists():
    """把已过期的生效中白名单改为已到期。"""

    from services.web.risk.whitelist.service import expire_whitelists

    expire_whitelists()
