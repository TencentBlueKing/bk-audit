# -*- coding: utf-8 -*-
import datetime
import hashlib
import json
import uuid
from typing import Optional

from blueapps.utils.logger import logger
from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from pydantic import ValidationError as PydanticValidationError

from api.bk_plugins_ai_agent.exceptions import AgentRateLimited
from core.exceptions import ApiRequestError
from services.web.common.monitor import RiskReportRenderFailedEvent
from services.web.risk.constants import (
    RISK_EVENT_LATEST_TIME_KEY,
    RISK_RENDER_LAST_SUCCESS_TIME_KEY,
    RISK_RENDER_LOCK_KEY,
    ContentQualityError,
    RiskReportStatus,
)
from services.web.risk.exceptions import ReportConfigError
from services.web.risk.models import Risk, RiskReport
from services.web.risk.report.quality import check_and_report_quality
from services.web.risk.report.task_submitter import render_risk_report_content
from services.web.risk.report_config import ReportConfig


class RiskReportHandler:
    """
    风险报告渲染处理器
    负责：锁管理、前置校验、渲染执行、尾部触发检测
    """

    def __init__(
        self,
        risk_id: str,
        task_id: str,
        checkpoint_key: Optional[str] = None,
        task_start_time: Optional[float] = None,
    ):
        self.risk_id = risk_id
        self.task_id = task_id
        self.checkpoint_key = checkpoint_key or task_id
        self.lock_key = RISK_RENDER_LOCK_KEY.format(risk_id=risk_id)
        self.latest_event_time_key = RISK_EVENT_LATEST_TIME_KEY.format(risk_id=risk_id)
        self.last_success_time_key = RISK_RENDER_LAST_SUCCESS_TIME_KEY.format(risk_id=risk_id)
        # 记录任务初始起始水位（跨限流重投时由任务透传首轮时间戳，避免漏掉持锁期间到达的新事件）
        self.task_start_time = (
            float(task_start_time) if task_start_time is not None else datetime.datetime.now().timestamp()
        )

    def run(self):
        """
        执行渲染流程

        流程：
        1. 验证/获取锁
        2. 业务逻辑（获取风险、校验、渲染、更新）
        3. finally 释放锁
        4. 正常完成或跳过过期任务后检查尾部触发（避免持锁窗口内新事件漏补跑）
        """
        logger.info("[RiskReportHandler] Start rendering for risk_id=%s, task_id=%s", self.risk_id, self.task_id)

        should_tail_trigger = False
        try:
            should_tail_trigger = self._run_with_lock()
        finally:
            # 统一释放锁
            self._release_lock()

        # 7. 在释放锁之后检查尾部触发
        if should_tail_trigger:
            self._handle_tail_trigger()

    def _run_with_lock(self) -> bool:
        """持锁执行渲染流程；返回是否需要在释放锁后检查尾部触发。"""
        # 1. 验证/获取锁
        if not self._ensure_lock_ownership():
            logger.info(
                "[RiskReportHandler] Failed to acquire lock. risk_id=%s, task_id=%s", self.risk_id, self.task_id
            )
            return False

        # 2. 获取风险单
        risk = self._get_risk()
        if not risk:
            logger.info("[RiskReportHandler] Risk not found. risk_id=%s, task_id=%s", self.risk_id, self.task_id)
            return False

        # 3. 校验风险单 (策略开启、报告开启)
        if not risk.can_auto_generate_report():
            logger.info("[RiskReportHandler] Render disabled. risk_id=%s, task_id=%s", self.risk_id, self.task_id)
            return False

        # 3.5 若已有更晚启动的任务完成落库，跳过渲染但在释放锁后仍检查持锁期间的新事件
        if self._is_stale_task():
            logger.info(
                "[RiskReportHandler] Skip stale render task before execution. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            return True

        # 4. 执行渲染
        report_content = self._render_report(risk)

        # 5. 更新前再次校验 (防止渲染期间配置变更或更新任务先完成落库)
        try:
            risk.refresh_from_db()
        except Risk.DoesNotExist:
            logger.info(
                "[RiskReportHandler] Risk not found during execution. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            return False

        if not risk.can_auto_generate_report():
            logger.info(
                "[RiskReportHandler] Render disabled during execution. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            return False

        if self._is_stale_task():
            logger.info(
                "[RiskReportHandler] Skip writing stale render result. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            return True

        # 5.5 内容质量检测（有问题则抛异常触发重试）
        self._check_content_quality(report_content)

        # 6. 更新报告
        self._update_report(content=report_content)

        logger.info("[RiskReportHandler] End rendering for risk_id=%s, task_id=%s", self.risk_id, self.task_id)
        return True

    def handle_max_retries_exceeded(self, exc: Exception):
        """
        处理重试次数耗尽的情况

        即使当前任务失败，也需要检查是否有新事件等待处理
        """
        logger.error(
            "[RiskReportHandler] Max retries reached. risk_id=%s, task_id=%s, error=%s", self.risk_id, self.task_id, exc
        )

        # 上报监控事件
        event = RiskReportRenderFailedEvent(
            target=f"risk_{self.risk_id}",
            context={"risk_id": self.risk_id, "task_id": self.task_id},
            extra={"error": str(exc)},
        )
        try:
            event.report()
            logger.info("[RiskReportHandler] Report event success. risk_id=%s, task_id=%s", self.risk_id, self.task_id)
        except ApiRequestError as e:
            logger.error(
                "[RiskReportHandler] Report event failed. risk_id=%s, task_id=%s, error=%s",
                self.risk_id,
                self.task_id,
                e,
            )

        # 检查是否需要尾部触发（让新事件有机会被处理）
        self._handle_tail_trigger()

    def _ensure_lock_ownership(self) -> bool:
        """
        验证锁所有权，如果锁不存在则尝试获取

        场景：
        1. 锁属于自己 → 续期并返回 True
        2. 锁不存在 → 尝试获取（nx=True 防止并发）
        3. 锁被他人持有 → 返回 False
        """
        current_lock = cache.get(self.lock_key)

        if current_lock == self.task_id:
            # 锁属于自己，续期
            cache.set(self.lock_key, self.task_id, timeout=settings.RENDER_TASK_TIMEOUT)
            return True
        elif current_lock is None:
            # 锁不存在，尝试获取（nx=True 防止并发）
            return cache.set(self.lock_key, self.task_id, nx=True, timeout=settings.RENDER_TASK_TIMEOUT)

        # 锁被他人持有
        return False

    def _release_lock(self):
        """释放锁（需验证所有权）"""
        current_lock = cache.get(self.lock_key)
        if current_lock == self.task_id:
            cache.delete(self.lock_key)
            logger.info("[RiskReportHandler] Lock released. risk_id=%s, task_id=%s", self.risk_id, self.task_id)
        else:
            logger.info(
                "[RiskReportHandler] Lock not owned. risk_id=%s, task_id=%s, current_lock=%s",
                self.risk_id,
                self.task_id,
                current_lock,
            )

    def _get_risk(self) -> Optional[Risk]:
        """获取风险单"""
        try:
            return Risk.objects.select_related("strategy").get(risk_id=self.risk_id)
        except Risk.DoesNotExist:
            logger.error("[RiskReportHandler] Risk not found. risk_id=%s, task_id=%s", self.risk_id, self.task_id)
            return None

    def _is_stale_task(self) -> bool:
        """判断当前任务是否已落后于最近一次成功落库的更晚渲染任务。"""
        last_success_time = cache.get(self.last_success_time_key)
        return last_success_time is not None and float(last_success_time) > self.task_start_time

    def _build_checkpoint_version(self, risk: Risk, report_config: ReportConfig) -> str:
        """计算本次渲染输入的版本指纹（模板/AI 变量配置 + 事件水位），输入变化时自动失效旧断点。"""
        version_payload = {
            "report_config": report_config.model_dump(mode="json"),
            "latest_event_time": str(cache.get(self.latest_event_time_key) or ""),
            "event_end_time": str(getattr(risk, "event_end_time", "") or ""),
        }
        serialized = json.dumps(version_payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    def _render_report(self, risk: Risk) -> str:
        """
        调用渲染器在当前进程内直接生成报告，避免跨队列同步等待造成 Worker 死锁与孤儿渲染。
        """
        # 解析报告配置；配置非法属于确定性错误，不应重试整份报告
        try:
            report_config = ReportConfig.model_validate(risk.strategy.report_config)
        except PydanticValidationError as exc:
            logger.error(
                "[RiskReportHandler] Invalid report config. risk_id=%s, task_id=%s, error=%s",
                self.risk_id,
                self.task_id,
                exc,
            )
            raise ReportConfigError(str(exc)) from exc

        # 进程内直接执行模板渲染（后台事件触发不使用缓存，按输入指纹校验 checkpoint 断点复用）
        checkpoint_version = self._build_checkpoint_version(risk, report_config)
        try:
            result = render_risk_report_content(
                risk=risk,
                report_config=report_config,
                enable_cache=False,
                checkpoint_key=self.checkpoint_key,
                checkpoint_version=checkpoint_version,
            )
            logger.info("[RiskReportHandler] Render task completed. risk_id=%s, task_id=%s", self.risk_id, self.task_id)
            return result if isinstance(result, str) else str(result)
        except AgentRateLimited:
            # 限流异常交给外层 AIAgentTask 退避重投，不在此按失败堆栈刷错误日志
            raise
        except Exception as e:
            logger.exception(
                "[RiskReportHandler] Render task failed: risk_id=%s, task_id=%s, error=%s",
                self.risk_id,
                self.task_id,
                e,
            )
            raise

    def _update_report(self, content: str):
        """更新报告内容并推进最近成功水位，防止较旧退避任务覆盖新报告。"""
        try:
            # 1. 尝试直接创建（最快，且原子）
            # 使用 atomic 包裹，确保 IntegrityError 只回滚这个 savepoint，不破坏外层事务
            with transaction.atomic():
                RiskReport.objects.create(risk_id=self.risk_id, content=content, status=RiskReportStatus.AUTO)
            logger.info("[RiskReportHandler] Report created. risk_id=%s", self.risk_id)
        except IntegrityError:
            # 2. 如果已存在（违反唯一约束），则更新
            RiskReport.objects.filter(risk_id=self.risk_id).update(content=content, status=RiskReportStatus.AUTO)
            logger.info("[RiskReportHandler] Report updated. risk_id=%s", self.risk_id)

        last_success_time = cache.get(self.last_success_time_key)
        watermark = (
            max(float(last_success_time), self.task_start_time)
            if last_success_time is not None
            else self.task_start_time
        )
        watermark_timeout = (
            max(int(settings.RENDER_TASK_TIMEOUT), int(settings.AI_AGENT_TASK_RETRY_DEADLINE_SECONDS)) + 3600
        )
        cache.set(self.last_success_time_key, watermark, timeout=watermark_timeout)

    def _check_content_quality(self, content: str):
        """检测报告内容质量，异常时上报监控事件并抛出 ContentQualityError

        调用公共函数 check_and_report_quality() 执行检测和上报；
        render_risk_report 会根据 ContentQualityError.retryable 决定是否重试。
        """
        issues = check_and_report_quality(
            content=content,
            risk_id=self.risk_id,
        )
        if issues:
            raise ContentQualityError(issues)

    def _handle_tail_trigger(self):
        """
        处理尾部触发：检查是否有新事件，直接触发新任务。

        水位取 max(task_start_time, last_success_time)，避免跳过过期任务时重复触发已落库的老事件，
        同时确保旧任务持锁期间到达的更新事件不会丢失。
        """
        latest_event_time = cache.get(self.latest_event_time_key)
        last_success_time = cache.get(self.last_success_time_key)
        effective_watermark = (
            max(self.task_start_time, float(last_success_time))
            if last_success_time is not None
            else self.task_start_time
        )

        if latest_event_time and float(latest_event_time) > effective_watermark:
            new_task_id = str(uuid.uuid4())
            logger.info(
                "[RiskReportHandler] New events arrived. Triggering new task with %ds delay. "
                "risk_id=%s, current_task_id=%s, new_task_id=%s",
                settings.RENDER_TASK_DELAY,
                self.risk_id,
                self.task_id,
                new_task_id,
            )

            # 直接触发新任务，新任务会自己获取锁
            from services.web.risk.tasks import render_risk_report

            render_risk_report.apply_async(
                kwargs={"risk_id": self.risk_id, "task_id": new_task_id},
                countdown=settings.RENDER_TASK_DELAY,
            )
        else:
            logger.info(
                "[RiskReportHandler] No new events. Task completed. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
