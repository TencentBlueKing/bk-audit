# -*- coding: utf-8 -*-
import datetime
import hashlib
import json
import math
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

# Redis 原子 CAS 脚本：只有当锁仍属于当前任务时才续期/交接或释放，防止误改或误删新任务的锁
_REDIS_CAS_SET_SCRIPT = (
    'if redis.call("GET", KEYS[1]) == ARGV[1] then '
    'redis.call("SET", KEYS[1], ARGV[2], "EX", tonumber(ARGV[3])); return 1 '
    "else return 0 end"
)
_REDIS_CAS_DELETE_SCRIPT = (
    'if redis.call("GET", KEYS[1]) == ARGV[1] then ' 'return redis.call("DEL", KEYS[1]) ' "else return 0 end"
)
# 锁在单次硬时限（RENDER_TASK_TIMEOUT + 60）之外额外留出的安全缓冲（秒）
_LOCK_TTL_BUFFER_SECONDS = 300


def _render_lock_ttl(*, countdown: float = 0) -> int:
    """计算锁有效期：覆盖排队/退避延迟 + 单次执行硬时限 + 缓冲，避免执行期间锁提前过期。"""
    return max(int(math.ceil(max(countdown, 0))) + int(settings.RENDER_TASK_TIMEOUT) + _LOCK_TTL_BUFFER_SECONDS, 60)


def _event_state_ttl() -> int:
    """计算最新事件水位与最近成功水位的有效期：覆盖排队 + 总重试 deadline + 单次硬时限 + 缓冲。"""
    return (
        max(int(settings.RENDER_TASK_TIMEOUT), int(settings.AI_AGENT_TASK_RETRY_DEADLINE_SECONDS))
        + int(settings.RENDER_TASK_TIMEOUT)
        + int(settings.RENDER_TASK_DELAY)
        + 3600
    )


def _cas_set_lock(lock_key: str, expected_task_id: str, new_task_id: str, timeout: int) -> bool:
    """原子比较并更新锁（续期或交接给下一个任务）；非 django-redis 后端回退为普通比较写入。"""
    client = getattr(cache, "client", None)
    if client is not None and hasattr(client, "get_client") and hasattr(client, "encode"):
        try:
            raw_redis = client.get_client(write=True)
            redis_key = cache.make_key(lock_key)
            updated = raw_redis.eval(
                _REDIS_CAS_SET_SCRIPT,
                1,
                redis_key,
                client.encode(expected_task_id),
                client.encode(new_task_id),
                int(timeout),
            )
            return bool(updated)
        except Exception:  # NOCC:broad-except(测试或非标准 Redis 客户端降级回退)
            logger.debug("[RiskReportLock] CAS set fallback to cache API for key=%s", lock_key)

    if cache.get(lock_key) != expected_task_id:
        return False
    cache.set(lock_key, new_task_id, timeout=timeout)
    return True


def _cas_delete_lock(lock_key: str, expected_task_id: str) -> bool:
    """原子比较并删除锁；仅在锁仍属于 expected_task_id 时删除。"""
    client = getattr(cache, "client", None)
    if client is not None and hasattr(client, "get_client") and hasattr(client, "encode"):
        try:
            raw_redis = client.get_client(write=True)
            redis_key = cache.make_key(lock_key)
            deleted = raw_redis.eval(
                _REDIS_CAS_DELETE_SCRIPT,
                1,
                redis_key,
                client.encode(expected_task_id),
            )
            return bool(deleted)
        except Exception:  # NOCC:broad-except(测试或非标准 Redis 客户端降级回退)
            logger.debug("[RiskReportLock] CAS delete fallback to cache API for key=%s", lock_key)

    if cache.get(lock_key) != expected_task_id:
        return False
    cache.delete(lock_key)
    return True


def _record_latest_event_time(latest_time_key: str, event_time: float) -> float:
    """单调推进最新事件水位并刷新长 TTL，避免执行超过 1800s 时待处理事件提前过期。"""
    existing = cache.get(latest_time_key)
    latest = max(float(existing), float(event_time)) if existing is not None else float(event_time)
    cache.set(latest_time_key, latest, timeout=_event_state_ttl())
    return latest


def schedule_render_task(
    risk_id: str,
    *,
    event_time: Optional[float] = None,
    delay: Optional[int] = None,
) -> Optional[str]:
    """统一调度入口：记录新事件水位，若当前无在途逻辑任务则拿锁并投递唯一渲染任务。

    - 已有在途任务（排队、执行、退避或等待补跑均持有锁）时，仅推进 latest_event_time 并返回 None。
    - MQ 投递失败时立即按所有权回滚锁，避免留下无人消费的幽灵锁卡住后续触发与前端轮询。
    """
    from services.web.risk.tasks import render_risk_report

    now = float(event_time) if event_time is not None else datetime.datetime.now().timestamp()
    countdown = int(settings.RENDER_TASK_DELAY) if delay is None else int(delay)
    latest_time_key = RISK_EVENT_LATEST_TIME_KEY.format(risk_id=risk_id)
    lock_key = RISK_RENDER_LOCK_KEY.format(risk_id=risk_id)

    _record_latest_event_time(latest_time_key, now)

    task_id = str(uuid.uuid4())
    lock_timeout = _render_lock_ttl(countdown=countdown)
    if not cache.set(lock_key, task_id, nx=True, timeout=lock_timeout):
        logger.info("[TriggerRender] Lock exists, updated latest time. risk_id=%s", risk_id)
        return None

    logger.info(
        "[TriggerRender] Acquired lock, triggering task with %ds delay. risk_id=%s, task_id=%s",
        countdown,
        risk_id,
        task_id,
    )
    try:
        render_risk_report.apply_async(
            kwargs={"risk_id": risk_id, "task_id": task_id},
            countdown=countdown,
        )
    except Exception:
        _cas_delete_lock(lock_key, task_id)
        logger.exception("[TriggerRender] Failed to enqueue render task, released lock. risk_id=%s", risk_id)
        raise
    return task_id


def cancel_pending_render(risk_id: str) -> None:
    """取消某风险的在途自动渲染归属（例如用户切换为手动报告或关闭自动生成时）。"""
    lock_key = RISK_RENDER_LOCK_KEY.format(risk_id=risk_id)
    cache.delete(lock_key)


class RiskReportHandler:
    """
    风险报告渲染处理器
    负责：全生命周期锁所有权校验、渲染执行、防越权写库、重试续期以及终态原子交接/释放。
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

    def run(self) -> bool:
        """
        执行单次渲染尝试。

        - 若未持有锁（已被撤销或被新任务接管）：直接退出，不触碰锁。
        - 若正常完成或确定无需继续渲染（风险不存在、已关自动生成、已落后较新报告）：执行终态收尾（交接或释放锁）。
        - 若渲染或质检抛出异常：保留锁交由外层 Task 决定续期重试还是终态收尾，避免退避期间放锁导致
          前端提前停止轮询或并发重复补跑。
        """
        logger.info("[RiskReportHandler] Start rendering for risk_id=%s, task_id=%s", self.risk_id, self.task_id)

        # 1. 严格校验锁所有权并原子续期，禁止失权任务重新抢占无主锁
        if not self._ensure_lock_ownership():
            logger.info(
                "[RiskReportHandler] Lock not owned, exiting. risk_id=%s, task_id=%s", self.risk_id, self.task_id
            )
            return False

        # 2. 获取风险单
        risk = self._get_risk()
        if not risk:
            logger.info("[RiskReportHandler] Risk not found. risk_id=%s, task_id=%s", self.risk_id, self.task_id)
            self._release_lock()
            return False

        # 3. 校验风险单 (策略开启、报告开启)
        if not risk.can_auto_generate_report():
            logger.info("[RiskReportHandler] Render disabled. risk_id=%s, task_id=%s", self.risk_id, self.task_id)
            self._release_lock()
            return False

        # 3.5 若已有更晚启动的任务完成落库，跳过渲染但在终态统一检查持锁期间的新事件
        if self._is_stale_task():
            logger.info(
                "[RiskReportHandler] Skip stale render task before execution. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            self.finalize(allow_tail_trigger=True, raise_on_enqueue_error=True)
            return False

        # 4. 执行渲染
        report_content = self._render_report(risk)

        # 5. 更新前再次校验 (防止渲染期间配置变更、失权或更新任务先完成落库)
        if not self._owns_lock():
            logger.info(
                "[RiskReportHandler] Lost lock during execution, skip write. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            return False

        try:
            risk.refresh_from_db()
        except Risk.DoesNotExist:
            logger.info(
                "[RiskReportHandler] Risk not found during execution. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            self._release_lock()
            return False

        if not risk.can_auto_generate_report():
            logger.info(
                "[RiskReportHandler] Render disabled during execution. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            self._release_lock()
            return False

        if self._is_stale_task():
            logger.info(
                "[RiskReportHandler] Skip writing stale render result. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            self.finalize(allow_tail_trigger=True, raise_on_enqueue_error=True)
            return False

        # 5.5 内容质量检测（有问题则抛异常交由外层决定重试或终态收尾）
        self._check_content_quality(report_content)

        # 6. 更新报告（事务内加行锁复核权限、锁所有权与非手动状态）
        updated = self._update_report(content=report_content)
        logger.info(
            "[RiskReportHandler] End rendering for risk_id=%s, task_id=%s, updated=%s",
            self.risk_id,
            self.task_id,
            updated,
        )

        # 7. 终态收尾：若有未覆盖新事件则原子交接给唯一补跑任务，否则原子释放锁
        self.finalize(allow_tail_trigger=updated, raise_on_enqueue_error=True)
        return updated

    def prepare_retry(self, *, countdown: float) -> bool:
        """重试退避前续期锁与最新事件水位，保持整个退避周期内逻辑归属和 report_generating 状态连续。"""
        lock_timeout = _render_lock_ttl(countdown=countdown)
        if not _cas_set_lock(self.lock_key, self.task_id, self.task_id, timeout=lock_timeout):
            logger.info(
                "[RiskReportHandler] Lost lock before retry, stop retrying. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            return False

        cache.touch(self.latest_event_time_key, timeout=_event_state_ttl())
        return True

    def finalize(self, *, allow_tail_trigger: bool = True, raise_on_enqueue_error: bool = False) -> None:
        """逻辑任务终态唯一出口：有待处理新事件时原子交接给唯一补跑任务，否则原子释放锁并复查竞态窗口。"""
        if not self._owns_lock():
            logger.info(
                "[RiskReportHandler] Skip finalize because lock is not owned. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            return

        if allow_tail_trigger and self._handle_tail_trigger(raise_on_enqueue_error=raise_on_enqueue_error):
            # 锁已原子交接给补跑任务，无需释放
            return

        released = self._release_lock()
        if released and allow_tail_trigger:
            # Double-check：闭合「读取水位 -> 释放锁」毫秒窗口内恰好有新事件到达被旧锁拦截的竞态
            pending_event_time = self._get_pending_event_time()
            if pending_event_time is not None:
                risk = self._get_risk()
                if risk and risk.can_auto_generate_report():
                    try:
                        schedule_render_task(self.risk_id, event_time=pending_event_time)
                    except Exception:
                        logger.exception(
                            "[RiskReportHandler] Post-release double-check schedule failed. risk_id=%s",
                            self.risk_id,
                        )

    def handle_max_retries_exceeded(self, exc: Exception):
        """处理重试预算耗尽或确定性失败：上报监控事件并执行统一终态交接/释放。"""
        logger.error(
            "[RiskReportHandler] Max retries reached. risk_id=%s, task_id=%s, error=%s",
            self.risk_id,
            self.task_id,
            exc,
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

        # 终态统一交接待处理新事件或释放锁
        self.finalize(allow_tail_trigger=True)

    def _owns_lock(self) -> bool:
        return cache.get(self.lock_key) == self.task_id

    def _ensure_lock_ownership(self) -> bool:
        """验证锁所有权并原子续期；仅在排队久等导致锁自然过期且仍满足恢复条件时允许重新认领。"""
        lock_ttl = _render_lock_ttl()
        if _cas_set_lock(self.lock_key, self.task_id, self.task_id, timeout=lock_ttl):
            return True

        # 锁已被其他在途任务持有，或当前任务已落后于较新完成任务时直接退出
        if cache.get(self.lock_key) is not None or self._is_stale_task():
            return False

        # 锁自然过期恢复：
        # 1) 存在未覆盖的 latest_event_time；或
        # 2) 首次排队任务因长时间积压导致锁和事件水位均自然过期，且尚无任何已落库报告与成功水位
        latest_event_time = cache.get(self.latest_event_time_key)
        last_success_time = cache.get(self.last_success_time_key)
        if latest_event_time is not None:
            if last_success_time is not None and float(latest_event_time) <= float(last_success_time):
                return False
        else:
            if last_success_time is not None or RiskReport.objects.filter(risk_id=self.risk_id).exists():
                return False

        risk = self._get_risk()
        if not risk or not risk.can_auto_generate_report():
            return False
        if RiskReport.objects.filter(risk_id=self.risk_id, status=RiskReportStatus.MANUAL).exists():
            return False

        acquired = bool(cache.set(self.lock_key, self.task_id, nx=True, timeout=lock_ttl))
        if acquired:
            logger.info(
                "[RiskReportHandler] Recovered expired queue lock. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
        return acquired

    def _release_lock(self) -> bool:
        """原子释放锁（仅释放仍属于 self.task_id 的锁，绝不误删新任务的锁）。"""
        if _cas_delete_lock(self.lock_key, self.task_id):
            logger.info("[RiskReportHandler] Lock released. risk_id=%s, task_id=%s", self.risk_id, self.task_id)
            return True
        logger.info(
            "[RiskReportHandler] Lock not owned. risk_id=%s, task_id=%s, current_lock=%s",
            self.risk_id,
            self.task_id,
            cache.get(self.lock_key),
        )
        return False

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
        """调用渲染器在当前进程内直接生成报告，避免跨队列同步等待造成 Worker 死锁与孤儿渲染。"""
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

    def _update_report(self, content: str) -> bool:
        """在事务行锁下校验所有权、自动生成开关与非手动状态后写入报告，防止失权任务覆盖手动或较新报告。"""
        with transaction.atomic():
            locked_risk = (
                Risk.objects.select_for_update().select_related("strategy").filter(risk_id=self.risk_id).first()
            )
            if not locked_risk or not locked_risk.can_auto_generate_report():
                logger.info(
                    "[RiskReportHandler] Skip write because auto generate disabled. risk_id=%s, task_id=%s",
                    self.risk_id,
                    self.task_id,
                )
                return False

            if not self._owns_lock():
                logger.info(
                    "[RiskReportHandler] Skip write because lock ownership lost. risk_id=%s, task_id=%s",
                    self.risk_id,
                    self.task_id,
                )
                return False

            existing = RiskReport.objects.select_for_update().filter(risk_id=self.risk_id).first()
            if existing is not None:
                if existing.status == RiskReportStatus.MANUAL:
                    logger.info(
                        "[RiskReportHandler] Skip overwriting manual report. risk_id=%s, task_id=%s",
                        self.risk_id,
                        self.task_id,
                    )
                    return False
                existing.content = content
                existing.status = RiskReportStatus.AUTO
                existing.save(update_fields=["content", "status"])
                logger.info("[RiskReportHandler] Report updated. risk_id=%s", self.risk_id)
            else:
                try:
                    with transaction.atomic():
                        RiskReport.objects.create(risk_id=self.risk_id, content=content, status=RiskReportStatus.AUTO)
                    logger.info("[RiskReportHandler] Report created. risk_id=%s", self.risk_id)
                except IntegrityError:
                    updated = (
                        RiskReport.objects.filter(risk_id=self.risk_id)
                        .exclude(status=RiskReportStatus.MANUAL)
                        .update(content=content, status=RiskReportStatus.AUTO)
                    )
                    if not updated:
                        return False
                    logger.info("[RiskReportHandler] Report updated after race. risk_id=%s", self.risk_id)

        last_success_time = cache.get(self.last_success_time_key)
        watermark = (
            max(float(last_success_time), self.task_start_time)
            if last_success_time is not None
            else self.task_start_time
        )
        cache.set(self.last_success_time_key, watermark, timeout=_event_state_ttl())
        return True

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

    def _get_pending_event_time(self) -> Optional[float]:
        """返回晚于有效水位的最新未覆盖事件时间；无未覆盖事件返回 None。"""
        latest_event_time = cache.get(self.latest_event_time_key)
        last_success_time = cache.get(self.last_success_time_key)
        effective_watermark = (
            max(self.task_start_time, float(last_success_time))
            if last_success_time is not None
            else self.task_start_time
        )
        if latest_event_time and float(latest_event_time) > effective_watermark:
            return float(latest_event_time)
        return None

    def _handle_tail_trigger(self, *, raise_on_enqueue_error: bool = False) -> bool:
        """检查持锁期间是否有未覆盖的新事件；如有则原子交接锁给唯一补跑任务并返回 True。

        水位取 max(task_start_time, last_success_time)，既不重复触发已落库的旧事件，
        又确保等待补跑期间 lock_key 不断链（前端持续显示生成中且无并发重复补跑）。
        """
        if self._get_pending_event_time() is None:
            logger.info(
                "[RiskReportHandler] No new events. Task completed. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            return False

        # 若风险已关闭自动生成，则不安排补跑
        risk = self._get_risk()
        if not risk or not risk.can_auto_generate_report():
            logger.info(
                "[RiskReportHandler] Skip tail trigger because auto render disabled. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            return False

        new_task_id = str(uuid.uuid4())
        countdown = int(settings.RENDER_TASK_DELAY)
        handover_ttl = _render_lock_ttl(countdown=countdown)
        if not _cas_set_lock(self.lock_key, self.task_id, new_task_id, timeout=handover_ttl):
            logger.info(
                "[RiskReportHandler] Skip tail trigger because lock ownership changed. risk_id=%s, task_id=%s",
                self.risk_id,
                self.task_id,
            )
            return False

        logger.info(
            "[RiskReportHandler] New events arrived. Handing over lock to new task with %ds delay. "
            "risk_id=%s, current_task_id=%s, new_task_id=%s",
            countdown,
            self.risk_id,
            self.task_id,
            new_task_id,
        )

        from services.web.risk.tasks import render_risk_report

        try:
            render_risk_report.apply_async(
                kwargs={"risk_id": self.risk_id, "task_id": new_task_id},
                countdown=countdown,
            )
        except Exception:
            if raise_on_enqueue_error:
                # 正常路径投递 Broker 失败时尝试把锁回退给当前任务，交由外层 Celery 重试交接
                restored = _cas_set_lock(
                    self.lock_key,
                    new_task_id,
                    self.task_id,
                    timeout=_render_lock_ttl(countdown=settings.RENDER_RETRY_DELAY),
                )
                if not restored:
                    _cas_delete_lock(self.lock_key, new_task_id)
                logger.exception(
                    "[RiskReportHandler] Tail trigger enqueue failed, restored=%s. risk_id=%s, task_id=%s",
                    restored,
                    self.risk_id,
                    self.task_id,
                )
                raise
            # 终态兜底路径不再递归重试：直接回滚刚交接的锁，避免死锁，保留 latest_event_time 供恢复
            _cas_delete_lock(self.lock_key, new_task_id)
            logger.exception(
                "[RiskReportHandler] Tail trigger enqueue failed, rolled back lock. risk_id=%s, new_task_id=%s",
                self.risk_id,
                new_task_id,
            )
            return False
        return True
