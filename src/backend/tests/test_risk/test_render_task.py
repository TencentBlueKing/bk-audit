# -*- coding: utf-8 -*-
import datetime
from unittest import mock

from django.core.cache import cache

from api.bk_plugins_ai_agent.exceptions import AgentRateLimited
from api.constants import AIAgentCode
from services.web.risk.constants import (
    RISK_EVENT_LATEST_TIME_KEY,
    RISK_RENDER_LAST_SUCCESS_TIME_KEY,
    RISK_RENDER_LOCK_KEY,
    ContentQualityError,
    RiskReportStatus,
)
from services.web.risk.exceptions import ReportConfigError
from services.web.risk.handlers.report import RiskReportHandler
from services.web.risk.handlers.risk import RiskHandler
from services.web.risk.models import Risk, RiskReport
from services.web.risk.tasks import render_risk_report
from services.web.strategy_v2.models import Strategy
from tests.base import TestCase


class TestCanAutoGenerateReport(TestCase):
    """测试 Risk.can_auto_generate_report 方法"""

    def setUp(self):
        self.strategy = Strategy.objects.create(
            strategy_id=100,
            strategy_name="Test Strategy",
            report_enabled=True,
            report_auto_render=True,
            report_config={"template": "default"},
        )
        self.risk = Risk.objects.create(
            risk_id="test_can_auto_001",
            strategy=self.strategy,
            raw_event_id="evt_can_auto_001",
            event_time=datetime.datetime.now(),
            auto_generate_report=True,
        )

    def test_can_auto_generate_report_all_enabled(self):
        """测试所有条件都满足时返回 True"""
        self.assertTrue(self.risk.can_auto_generate_report())

    def test_can_auto_generate_report_report_enabled_false(self):
        """测试 report_enabled=False 时返回 False"""
        self.strategy.report_enabled = False
        self.strategy.save()
        self.risk.refresh_from_db()
        self.assertFalse(self.risk.can_auto_generate_report())

    def test_can_auto_generate_report_auto_render_false(self):
        """测试 report_auto_render=False 时返回 False"""
        self.strategy.report_auto_render = False
        self.strategy.save()
        self.risk.refresh_from_db()
        self.assertFalse(self.risk.can_auto_generate_report())

    def test_can_auto_generate_report_risk_auto_generate_false(self):
        """测试 risk.auto_generate_report=False 时返回 False"""
        self.risk.auto_generate_report = False
        self.risk.save()
        self.assertFalse(self.risk.can_auto_generate_report())

    def test_can_auto_generate_report_multiple_disabled(self):
        """测试多个条件同时关闭时返回 False"""
        self.strategy.report_enabled = False
        self.strategy.report_auto_render = False
        self.strategy.save()
        self.risk.auto_generate_report = False
        self.risk.save()
        self.risk.refresh_from_db()
        self.assertFalse(self.risk.can_auto_generate_report())


class TestRiskRenderTask(TestCase):
    def setUp(self):
        # Setup strategy and risk
        self.strategy = Strategy.objects.create(
            strategy_id=1, strategy_name="Test Strategy", report_enabled=True, report_config={"template": "default"}
        )
        self.risk = Risk.objects.create(
            risk_id="test_risk_001",
            strategy=self.strategy,
            raw_event_id="evt_001",
            event_time=datetime.datetime.now(),
            auto_generate_report=True,
        )
        self.lock_key = RISK_RENDER_LOCK_KEY.format(risk_id=self.risk.risk_id)
        self.latest_time_key = RISK_EVENT_LATEST_TIME_KEY.format(risk_id=self.risk.risk_id)
        self.last_success_key = RISK_RENDER_LAST_SUCCESS_TIME_KEY.format(risk_id=self.risk.risk_id)

        # Clear cache
        cache.delete(self.lock_key)
        cache.delete(self.latest_time_key)
        cache.delete(self.last_success_key)

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    def test_trigger_render_task_success(self, mock_apply_async):
        """测试：正常触发渲染任务"""
        handler = RiskHandler()
        handler.trigger_render_task(self.risk)

        # 验证 Redis 状态
        assert cache.get(self.lock_key) is not None
        assert cache.get(self.latest_time_key) is not None

        # 验证任务触发 (使用 apply_async 和 countdown)
        mock_apply_async.assert_called_once()
        call_kwargs = mock_apply_async.call_args.kwargs
        assert call_kwargs["kwargs"]["risk_id"] == self.risk.risk_id
        assert "countdown" in call_kwargs

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    def test_trigger_render_task_debounce(self, mock_apply_async):
        """测试：防抖逻辑（已有锁时不触发）"""
        # 先手动上锁
        cache.set(self.lock_key, "some-other-uuid")

        handler = RiskHandler()
        handler.trigger_render_task(self.risk)

        # 验证 Redis 时间已更新
        assert cache.get(self.latest_time_key) is not None

        # 验证任务未再次触发
        mock_apply_async.assert_not_called()

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    def test_trigger_render_task_disabled(self, mock_apply_async):
        """测试：功能关闭时不触发"""
        self.risk.auto_generate_report = False
        self.risk.save()

        handler = RiskHandler()
        handler.trigger_render_task(self.risk)

        mock_apply_async.assert_not_called()
        assert cache.get(self.lock_key) is None

    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_render_task_execution(self, mock_render_content):
        """测试：任务在进程内直接渲染并落库，不跨队列阻塞等待"""
        mock_render_content.return_value = "Auto generated report"

        task_id = "test-task-uuid"
        # 上锁（模拟 Handler 触发，锁持有者是 task_id）
        cache.set(self.lock_key, task_id)

        # 执行任务
        render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        # 验证进程内直调 render_risk_report_content 并透传 checkpoint_key
        mock_render_content.assert_called_once()
        self.assertEqual(mock_render_content.call_args.kwargs["checkpoint_key"], task_id)

        # 验证报告生成
        report = RiskReport.objects.get(risk_id=self.risk.risk_id)
        assert report.content == "Auto generated report"
        assert report.status == RiskReportStatus.AUTO

        # 验证锁释放
        assert cache.get(self.lock_key) is None

    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_render_task_disable_cache_for_auto_trigger(self, mock_render_content):
        """测试：后台事件触发时 enable_cache=False"""
        mock_render_content.return_value = "Auto generated report"

        task_id = "test-task-uuid"
        cache.set(self.lock_key, task_id)

        render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        # 验证 render_risk_report_content 被调用时 enable_cache=False
        mock_render_content.assert_called_once()
        call_kwargs = mock_render_content.call_args[1]
        self.assertFalse(call_kwargs["enable_cache"])

    def test_lock_ownership_fail(self):
        """测试：锁被抢占/过期，任务自动退出"""
        task_id = "my-task-uuid"
        # Redis 中是别人的锁
        cache.set(self.lock_key, "other-task-uuid")

        # 执行任务
        render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        # 验证：没有进行渲染（因为没有 Mock render，如果执行了 render 会报错或需要 mock）
        # 我们可以验证锁没有被释放（依然是别人的）
        assert cache.get(self.lock_key) == "other-task-uuid"

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_render_task_tail_trigger(self, mock_render_content, mock_apply_async):
        """测试：尾部触发逻辑"""
        mock_render_content.return_value = "report content"

        task_id = "task-uuid-1"
        start_time = datetime.datetime.now().timestamp()

        # 模拟新事件
        new_event_time = start_time + 1000
        cache.set(self.latest_time_key, new_event_time)
        cache.set(self.lock_key, task_id)

        # 执行任务
        render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        # 验证递归触发 (使用 apply_async 和 countdown)
        mock_apply_async.assert_called_once()
        call_kwargs = mock_apply_async.call_args.kwargs
        assert call_kwargs["kwargs"]["risk_id"] == self.risk.risk_id
        new_task_id = call_kwargs["kwargs"]["task_id"]
        assert new_task_id != task_id  # 应该是新的 UUID
        assert "countdown" in call_kwargs

        # 验证锁已原子交接给新补跑任务（等待补跑期间详情页保持生成中且不留无锁空窗）
        assert cache.get(self.lock_key) == new_task_id

    def test_handler_validate_fail(self):
        """测试：校验失败释放锁"""
        self.risk.auto_generate_report = False
        self.risk.save()

        task_id = "test-uuid"
        cache.set(self.lock_key, task_id)

        handler = RiskReportHandler(self.risk.risk_id, task_id)
        handler.run()

        # 验证锁释放
        assert cache.get(self.lock_key) is None

    @mock.patch("services.web.risk.tasks.render_risk_report.retry")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_render_task_retry_on_failure(self, mock_render_content, mock_retry):
        """测试：渲染失败触发重试"""
        mock_render_content.side_effect = Exception("Render service unavailable")

        task_id = "test-task-uuid"
        cache.set(self.lock_key, task_id)

        # 调用任务函数
        render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        # 验证 retry 被调用且参数正确（不再传 exc 参数）
        mock_retry.assert_called_once()
        call_kwargs = mock_retry.call_args[1]
        assert call_kwargs["countdown"] == 10
        assert "exc" not in call_kwargs

    @mock.patch("core.monitor.api.bk_monitor.report_event")
    @mock.patch("services.web.risk.tasks.render_risk_report.retry")
    def test_render_task_does_not_retry_invalid_report_config(self, mock_retry, mock_report_event):
        """报告配置无法解析是确定性错误，不重试整份报告。"""
        self.strategy.report_config = {"template": "", "ai_variables": [{"name": "invalid_name"}]}
        self.strategy.save()

        task_id = "test-task-uuid"
        cache.set(self.lock_key, task_id)

        with self.assertRaises(ReportConfigError):
            render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        mock_retry.assert_not_called()
        mock_report_event.assert_called_once()

    @mock.patch("core.monitor.api.bk_monitor.report_event")
    @mock.patch("services.web.risk.tasks.render_risk_report.retry")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_render_task_does_not_retry_template_error(self, mock_render_content, mock_retry, mock_report_event):
        """模板渲染错误属于永久失败，不再重跑整份报告。"""
        mock_render_content.return_value = "[Render Error: invalid template] " * 2

        task_id = "test-task-uuid"
        cache.set(self.lock_key, task_id)

        with self.assertRaises(ContentQualityError) as ctx:
            render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        self.assertFalse(ctx.exception.retryable)
        mock_retry.assert_not_called()
        self.assertGreaterEqual(mock_report_event.call_count, 1)

    @mock.patch("core.monitor.api.bk_monitor.report_event")
    @mock.patch("services.web.risk.tasks.render_risk_report.retry")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_render_task_rate_limited_delegates_to_ai_agent_task(
        self, mock_render_content, mock_retry, mock_report_event
    ):
        """Agent 限流交给 AIAgentTask 退避重投；首次限流不触发报告级失败告警。"""
        from celery.exceptions import Retry

        mock_render_content.side_effect = AgentRateLimited(AIAgentCode.AUDIT_REPORT)
        mock_retry.side_effect = Retry("rate limited")

        task_id = "test-task-uuid"
        cache.set(self.lock_key, task_id)

        with self.assertRaises(Retry):
            render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        mock_retry.assert_called_once()
        mock_report_event.assert_not_called()
        # 退避期间继续持有锁并续期，避免前端提前停止轮询或并发重复调度
        self.assertEqual(cache.get(self.lock_key), task_id)

    @mock.patch("core.monitor.api.bk_monitor.report_event")
    @mock.patch("services.web.risk.tasks.render_risk_report.retry_agent_rate_limit")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_render_task_rate_limit_exhausted_reports_failure(
        self, mock_render_content, mock_retry_rate_limit, mock_report_event
    ):
        """Agent 限流预算耗尽后触发 on_agent_rate_limit_exhausted 上报失败事件。"""
        err = AgentRateLimited(AIAgentCode.AUDIT_REPORT)
        mock_render_content.side_effect = err
        mock_retry_rate_limit.side_effect = err

        task_id = "test-task-uuid"
        cache.set(self.lock_key, task_id)

        with self.assertRaises(AgentRateLimited):
            render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        mock_report_event.assert_called_once()
        self.assertIsNone(cache.get(self.lock_key))

    @mock.patch("core.monitor.api.bk_monitor.report_event")
    @mock.patch("services.web.risk.tasks.render_risk_report.retry")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_render_task_retries_content_generation_issue(self, mock_render_content, mock_retry, mock_report_event):
        """空内容等生成类质量问题仍允许报告级重试。"""
        mock_render_content.return_value = ""

        task_id = "test-task-uuid"
        cache.set(self.lock_key, task_id)

        render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        mock_retry.assert_called_once()
        self.assertEqual(mock_report_event.call_count, 1)

    @mock.patch("core.monitor.api.bk_monitor.report_event")
    @mock.patch("services.web.risk.tasks.render_risk_report.retry")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_render_task_max_retries_exceeded(self, mock_render_content, mock_retry, mock_report_event):
        """测试：达到最大重试次数后正确处理"""
        mock_render_content.side_effect = Exception("Persistent failure")

        task_id = "test-task-uuid"
        cache.set(self.lock_key, task_id)

        # 模拟 retry 抛出 MaxRetriesExceededError（达到最大重试次数）
        from celery.exceptions import MaxRetriesExceededError

        mock_retry.side_effect = MaxRetriesExceededError("Max retries exceeded")

        # 调用任务函数（达到最大重试次数后会 re-raise MaxRetriesExceededError）
        with self.assertRaises(MaxRetriesExceededError):
            render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        # 验证锁被释放
        assert cache.get(self.lock_key) is None

        # 验证监控事件被上报
        mock_report_event.assert_called_once()

    @mock.patch("core.monitor.api.bk_monitor.report_event")
    @mock.patch("services.web.risk.tasks.render_risk_report.retry")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_report_retry_budget_isolated_after_rate_limit_retries(
        self, mock_render_content, mock_retry, mock_report_event
    ):
        """连续 3 次限流重投后，首次可重试质检失败仍保有完整报告级重试预算。"""
        from celery.exceptions import MaxRetriesExceededError, Retry

        from services.web.common.ai import AGENT_RETRY_COUNT_HEADER
        from services.web.risk.tasks import REPORT_RETRY_COUNT_HEADER

        mock_render_content.return_value = ""  # 触发可重试的内容质量异常
        mock_retry.side_effect = Retry("report retry")

        task_id = "test-isolated-budget"
        cache.set(self.lock_key, task_id)

        render_risk_report.push_request(
            id="celery-task-1",
            retries=3,
            headers={AGENT_RETRY_COUNT_HEADER: 3},
        )
        try:
            with self.assertRaises(Retry):
                render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)
        finally:
            render_risk_report.pop_request()

        mock_retry.assert_called_once()
        retry_kwargs = mock_retry.call_args.kwargs
        self.assertEqual(retry_kwargs["max_retries"], 4)
        self.assertEqual(retry_kwargs["headers"][REPORT_RETRY_COUNT_HEADER], 1)
        self.assertEqual(retry_kwargs["headers"][AGENT_RETRY_COUNT_HEADER], 3)

        # 当报告级重试次数达到 RENDER_MAX_RETRY=3 时才耗尽并上报最终失败
        mock_retry.reset_mock()
        mock_report_event.reset_mock()
        cache.set(self.lock_key, task_id)
        render_risk_report.push_request(
            id="celery-task-1",
            retries=6,
            headers={AGENT_RETRY_COUNT_HEADER: 3, REPORT_RETRY_COUNT_HEADER: 3},
        )
        try:
            with self.assertRaises(MaxRetriesExceededError):
                render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)
        finally:
            render_risk_report.pop_request()

        mock_retry.assert_not_called()
        # 1 次内容质量告警 + 1 次最终失败告警
        self.assertEqual(mock_report_event.call_count, 2)

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    @mock.patch("core.monitor.api.bk_monitor.report_event")
    @mock.patch("services.web.risk.tasks.render_risk_report.retry_agent_rate_limit")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_rate_limit_exhausted_preserves_start_time_for_tail_trigger(
        self, mock_render_content, mock_retry_rate_limit, mock_report_event, mock_apply_async
    ):
        """持锁渲染期间收到新事件且本轮限流耗尽时，耗尽回调保留初始水位并触发尾部补跑。"""
        err = AgentRateLimited(AIAgentCode.AUDIT_REPORT)
        task_id = "test-exhausted-tail"
        cache.set(self.lock_key, task_id)

        def render_and_new_event(*args, **kwargs):
            # 模拟持锁渲染期间（晚于 task_start_time）收到新事件，仅更新 latest_event_time
            cache.set(self.latest_time_key, datetime.datetime.now().timestamp() + 5)
            raise err

        mock_render_content.side_effect = render_and_new_event
        mock_retry_rate_limit.side_effect = err

        with self.assertRaises(AgentRateLimited):
            render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        mock_report_event.assert_called_once()
        mock_apply_async.assert_called_once()
        self.assertEqual(mock_apply_async.call_args.kwargs["kwargs"]["risk_id"], self.risk.risk_id)

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_rate_limit_retry_preserves_initial_watermark_for_tail_trigger(self, mock_render_content, mock_apply_async):
        """跨次限流重投恢复成功后，仍沿用首轮起始水位触发持锁期间到达新事件的尾部补跑。"""
        from services.web.risk.tasks import RENDER_TASK_START_TIME_HEADER

        mock_render_content.return_value = "Recovered report after rate limit"
        initial_start = datetime.datetime.now().timestamp() - 120
        # 新事件在首轮启动后 10 秒到达（早于本次重投执行时刻，但晚于首轮水位）
        cache.set(self.latest_time_key, initial_start + 10)
        task_id = "test-watermark-resume"
        cache.set(self.lock_key, task_id)

        render_risk_report.push_request(
            id="celery-task-resume",
            retries=1,
            headers={RENDER_TASK_START_TIME_HEADER: initial_start},
        )
        try:
            render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)
        finally:
            render_risk_report.pop_request()

        mock_apply_async.assert_called_once()
        self.assertEqual(mock_apply_async.call_args.kwargs["kwargs"]["risk_id"], self.risk.risk_id)

    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_stale_retry_does_not_overwrite_newer_report(self, mock_render_content):
        """较晚任务已完成落库后，更早启动的旧退避任务重拿锁时直接退出，不覆盖较新报告。"""
        base_time = datetime.datetime.now().timestamp()
        newer_task_id = "newer-task"
        older_task_id = "older-task"

        # 较晚任务先完成渲染并落库
        mock_render_content.return_value = "Newer report content"
        cache.set(self.lock_key, newer_task_id)
        RiskReportHandler(risk_id=self.risk.risk_id, task_id=newer_task_id, task_start_time=base_time + 20).run()

        # 更早启动的旧退避任务随后重拿锁
        mock_render_content.reset_mock()
        mock_render_content.return_value = "Stale report content"
        cache.set(self.lock_key, older_task_id)
        RiskReportHandler(risk_id=self.risk.risk_id, task_id=older_task_id, task_start_time=base_time).run()

        mock_render_content.assert_not_called()
        report = RiskReport.objects.get(risk_id=self.risk.risk_id)
        self.assertEqual(report.content, "Newer report content")

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_stale_retry_hands_off_pending_events_without_retriggering_covered_events(
        self, mock_render_content, mock_apply_async
    ):
        """过期任务跳过渲染时：若持锁前仅存在已被新任务覆盖的事件不重复触发；若期间到达更新事件则接力补跑。"""
        base_time = datetime.datetime.now().timestamp()
        newer_task_id = "newer-task"
        older_task_id = "older-task"

        # 较晚任务 (base_time + 20) 先完成渲染并落库，覆盖了 base_time + 10 的事件
        cache.set(self.latest_time_key, base_time + 10)
        mock_render_content.return_value = "Newer report content"
        cache.set(self.lock_key, newer_task_id)
        RiskReportHandler(risk_id=self.risk.risk_id, task_id=newer_task_id, task_start_time=base_time + 20).run()
        mock_apply_async.assert_not_called()

        # 场景 1：旧任务回来拿锁，latest_event_time 仍为 base_time + 10（<= last_success_time），不应重复触发
        mock_render_content.reset_mock()
        cache.set(self.lock_key, older_task_id)
        RiskReportHandler(risk_id=self.risk.risk_id, task_id=older_task_id, task_start_time=base_time).run()
        mock_render_content.assert_not_called()
        mock_apply_async.assert_not_called()
        self.assertIsNone(cache.get(self.lock_key))

        # 场景 2：旧任务持锁期间到达新事件 (base_time + 30 > last_success_time)，跳过渲染并将锁原子交接给唯一补跑任务
        cache.set(self.latest_time_key, base_time + 30)
        cache.set(self.lock_key, older_task_id)
        RiskReportHandler(risk_id=self.risk.risk_id, task_id=older_task_id, task_start_time=base_time).run()
        mock_render_content.assert_not_called()
        mock_apply_async.assert_called_once()
        next_task_id = mock_apply_async.call_args.kwargs["kwargs"]["task_id"]
        self.assertEqual(mock_apply_async.call_args.kwargs["kwargs"]["risk_id"], self.risk.risk_id)
        self.assertEqual(cache.get(self.lock_key), next_task_id)

    def test_checkpoint_invalidated_when_strategy_config_changes_across_retries(self):
        """退避重投期间策略模板或 AI 提示词变化时，checkpoint 指纹变化并丢弃旧变量结果。"""
        from services.web.risk.report.renderer import _checkpoint_cache_key

        self.strategy.report_config = {
            "template": "{{ ai.summary }}|{{ ai.detail }}",
            "ai_variables": [
                {"name": "ai.summary", "prompt_template": "PROMPT_V1"},
                {"name": "ai.detail", "prompt_template": "PROMPT_DETAIL"},
            ],
        }
        self.strategy.save()

        prompts_seen = []

        def fake_execute_ai_agent(self_provider, prompt: str) -> str:
            prompts_seen.append(prompt)
            if "PROMPT_DETAIL" in prompt and len(prompts_seen) <= 2:
                raise AgentRateLimited(AIAgentCode.AUDIT_REPORT)
            return f"RESULT({prompt})"

        task_id = "test-ckpt-version"
        ckpt_key = f"ckpt-{task_id}"
        self.addCleanup(cache.delete, _checkpoint_cache_key(ckpt_key))

        with mock.patch("services.web.risk.report.providers.AIProvider._execute_ai_agent", new=fake_execute_ai_agent):
            cache.set(self.lock_key, task_id)
            with self.assertRaises(AgentRateLimited):
                RiskReportHandler(risk_id=self.risk.risk_id, task_id=task_id, checkpoint_key=ckpt_key).run()

            # 退避期间修改策略 prompt
            self.strategy.report_config = {
                "template": "{{ ai.summary }}|{{ ai.detail }}",
                "ai_variables": [
                    {"name": "ai.summary", "prompt_template": "PROMPT_V2"},
                    {"name": "ai.detail", "prompt_template": "PROMPT_DETAIL"},
                ],
            }
            self.strategy.save()

            cache.set(self.lock_key, task_id)
            RiskReportHandler(risk_id=self.risk.risk_id, task_id=task_id, checkpoint_key=ckpt_key).run()

        report = RiskReport.objects.get(risk_id=self.risk.risk_id)
        self.assertIn("RESULT(PROMPT_V2)", report.content)
        self.assertNotIn("RESULT(PROMPT_V1)", report.content)
        self.assertIn("PROMPT_V2", prompts_seen)


class TestRiskReportHandlerUnit(TestCase):
    """RiskReportHandler 单元测试 - 细粒度方法测试"""

    def setUp(self):
        self.strategy = Strategy.objects.create(
            strategy_id=2, strategy_name="Test Strategy 2", report_enabled=True, report_config={"template": "default"}
        )
        self.risk = Risk.objects.create(
            risk_id="test_risk_002",
            strategy=self.strategy,
            raw_event_id="evt_002",
            event_time=datetime.datetime.now(),
            auto_generate_report=True,
        )
        self.task_id = "handler-test-uuid"
        self.handler = RiskReportHandler(risk_id=self.risk.risk_id, task_id=self.task_id)
        self.lock_key = RISK_RENDER_LOCK_KEY.format(risk_id=self.risk.risk_id)
        self.latest_time_key = RISK_EVENT_LATEST_TIME_KEY.format(risk_id=self.risk.risk_id)
        self.last_success_key = RISK_RENDER_LAST_SUCCESS_TIME_KEY.format(risk_id=self.risk.risk_id)

        # Clear cache
        cache.delete(self.lock_key)
        cache.delete(self.latest_time_key)
        cache.delete(self.last_success_key)

    def test_ensure_lock_ownership_renew(self):
        """测试锁续期场景"""
        # 锁属于自己
        cache.set(self.lock_key, self.task_id)

        result = self.handler._ensure_lock_ownership()

        self.assertTrue(result)
        # 验证锁仍然存在
        self.assertEqual(cache.get(self.lock_key), self.task_id)

    def test_ensure_lock_ownership_rejects_missing_lock(self):
        """测试已存在报告且无新事件水位时，锁缺失禁止失权任务重抢锁"""
        RiskReport.objects.create(risk=self.risk, content="Existing report", status=RiskReportStatus.AUTO)
        cache.delete(self.lock_key)

        result = self.handler._ensure_lock_ownership()

        self.assertFalse(result)
        self.assertIsNone(cache.get(self.lock_key))

    def test_ensure_lock_ownership_held_by_other(self):
        """测试锁被他人持有"""
        cache.set(self.lock_key, "other-task-id")

        result = self.handler._ensure_lock_ownership()

        self.assertFalse(result)
        # 验证锁未被篡改
        self.assertEqual(cache.get(self.lock_key), "other-task-id")

    def test_release_lock_ownership_check(self):
        """测试释放锁时验证所有权"""
        cache.set(self.lock_key, self.task_id)

        self.handler._release_lock()

        self.assertIsNone(cache.get(self.lock_key))

    def test_release_lock_not_delete_others(self):
        """测试不误删他人的锁"""
        cache.set(self.lock_key, "other-task-id")

        self.handler._release_lock()

        # 他人的锁应该仍然存在
        self.assertEqual(cache.get(self.lock_key), "other-task-id")

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    def test_handle_tail_trigger_new_events(self, mock_apply_async):
        """测试尾部触发逻辑 - 有新事件时原子交接锁给唯一补跑任务"""
        self.handler.task_start_time = 1000.0
        cache.set(self.lock_key, self.task_id)
        cache.set(self.latest_time_key, "1500.0")  # 有新事件

        triggered = self.handler._handle_tail_trigger()

        self.assertTrue(triggered)
        mock_apply_async.assert_called_once()
        call_kwargs = mock_apply_async.call_args.kwargs
        self.assertEqual(call_kwargs["kwargs"]["risk_id"], self.handler.risk_id)
        new_task_id = call_kwargs["kwargs"]["task_id"]
        self.assertNotEqual(new_task_id, self.handler.task_id)
        self.assertEqual(cache.get(self.lock_key), new_task_id)
        self.assertIn("countdown", call_kwargs)

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    def test_handle_tail_trigger_no_new_events(self, mock_apply_async):
        """测试尾部触发逻辑 - 无新事件"""
        self.handler.task_start_time = 1000.0
        cache.set(self.latest_time_key, "500.0")  # 无新事件

        self.handler._handle_tail_trigger()

        mock_apply_async.assert_not_called()

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    def test_handle_tail_trigger_no_cache(self, mock_apply_async):
        """测试尾部触发逻辑 - 无缓存记录"""
        self.handler.task_start_time = 1000.0
        cache.delete(self.latest_time_key)

        self.handler._handle_tail_trigger()

        mock_apply_async.assert_not_called()

    def test_update_report_create_new(self):
        """测试创建新报告"""
        cache.set(self.lock_key, self.task_id)
        updated = self.handler._update_report(content="Test Report Content")

        self.assertTrue(updated)
        report = RiskReport.objects.get(risk_id=self.risk.risk_id)
        self.assertEqual(report.content, "Test Report Content")
        self.assertEqual(report.status, RiskReportStatus.AUTO)

    def test_update_report_update_existing(self):
        """测试更新已存在的自动报告"""
        RiskReport.objects.create(risk=self.risk, content="Old Content", status=RiskReportStatus.AUTO)
        cache.set(self.lock_key, self.task_id)

        updated = self.handler._update_report(content="New Content")

        self.assertTrue(updated)
        report = RiskReport.objects.get(risk_id=self.risk.risk_id)
        self.assertEqual(report.content, "New Content")
        self.assertEqual(report.status, RiskReportStatus.AUTO)

    def test_update_report_does_not_overwrite_manual_report(self):
        """切换为手动报告后，在途自动渲染任务不得覆盖手动结果"""
        RiskReport.objects.create(risk=self.risk, content="Manual Content", status=RiskReportStatus.MANUAL)
        cache.set(self.lock_key, self.task_id)

        updated = self.handler._update_report(content="Auto Content")

        self.assertFalse(updated)
        report = RiskReport.objects.get(risk_id=self.risk.risk_id)
        self.assertEqual(report.content, "Manual Content")
        self.assertEqual(report.status, RiskReportStatus.MANUAL)

    def test_update_report_rejects_lost_lock(self):
        """失去锁所有权后不得写回数据库"""
        cache.set(self.lock_key, "newer-task-id")

        updated = self.handler._update_report(content="Stale Content")

        self.assertFalse(updated)
        self.assertFalse(RiskReport.objects.filter(risk_id=self.risk.risk_id).exists())

    @mock.patch.object(RiskReportHandler, "_ensure_lock_ownership", return_value=True)
    @mock.patch.object(RiskReportHandler, "_owns_lock", return_value=True)
    @mock.patch.object(RiskReportHandler, "_get_risk")
    @mock.patch.object(RiskReportHandler, "_render_report")
    @mock.patch.object(RiskReportHandler, "_check_content_quality")
    @mock.patch.object(RiskReportHandler, "_update_report", return_value=True)
    @mock.patch.object(RiskReportHandler, "_release_lock")
    @mock.patch.object(RiskReportHandler, "_handle_tail_trigger", return_value=False)
    def test_run_success_flow(
        self, mock_tail, mock_release, mock_update, mock_quality, mock_render, mock_get_risk, mock_owns, mock_lock
    ):
        """测试正常执行流程"""
        mock_risk = mock.MagicMock()
        mock_risk.can_auto_generate_report.return_value = True
        mock_get_risk.return_value = mock_risk
        mock_render.return_value = "渲染内容"

        self.handler.run()

        mock_lock.assert_called_once()
        mock_get_risk.assert_called_once()
        mock_render.assert_called_once_with(mock_risk)
        mock_quality.assert_called_once_with("渲染内容")
        mock_update.assert_called_once()
        mock_tail.assert_called_once()
        mock_release.assert_called_once()

    @mock.patch.object(RiskReportHandler, "_ensure_lock_ownership", return_value=False)
    @mock.patch.object(RiskReportHandler, "_get_risk")
    @mock.patch.object(RiskReportHandler, "_release_lock")
    def test_run_lock_failed(self, mock_release, mock_get_risk, mock_lock):
        """测试未持有锁时直接退出，不触碰他人的锁"""
        self.handler.run()

        mock_lock.assert_called_once()
        mock_get_risk.assert_not_called()
        mock_release.assert_not_called()

    @mock.patch.object(RiskReportHandler, "_ensure_lock_ownership", return_value=True)
    @mock.patch.object(RiskReportHandler, "_get_risk", return_value=None)
    @mock.patch.object(RiskReportHandler, "_render_report")
    @mock.patch.object(RiskReportHandler, "_release_lock")
    def test_run_risk_not_found(self, mock_release, mock_render, mock_get_risk, mock_lock):
        """测试风险不存在时退出"""
        self.handler.run()

        mock_render.assert_not_called()
        mock_release.assert_called_once()

    @mock.patch.object(RiskReportHandler, "_ensure_lock_ownership", return_value=True)
    @mock.patch.object(RiskReportHandler, "_get_risk")
    @mock.patch.object(RiskReportHandler, "_render_report")
    @mock.patch.object(RiskReportHandler, "_release_lock")
    def test_run_risk_cannot_generate(self, mock_release, mock_render, mock_get_risk, mock_lock):
        """测试风险不满足生成条件时退出"""
        mock_risk = mock.MagicMock()
        mock_risk.can_auto_generate_report.return_value = False
        mock_get_risk.return_value = mock_risk

        self.handler.run()

        mock_render.assert_not_called()
        mock_release.assert_called_once()

    @mock.patch.object(RiskReportHandler, "_ensure_lock_ownership", return_value=True)
    @mock.patch.object(RiskReportHandler, "_get_risk")
    @mock.patch.object(RiskReportHandler, "_render_report", side_effect=Exception("渲染失败"))
    @mock.patch.object(RiskReportHandler, "_release_lock")
    @mock.patch.object(RiskReportHandler, "_handle_tail_trigger")
    def test_run_render_exception(self, mock_tail, mock_release, mock_render, mock_get_risk, mock_lock):
        """测试渲染异常时保留锁交由外层 Task 决定续期重试或终态收尾"""
        mock_risk = mock.MagicMock()
        mock_risk.can_auto_generate_report.return_value = True
        mock_get_risk.return_value = mock_risk

        with self.assertRaises(Exception) as context:
            self.handler.run()

        self.assertIn("渲染失败", str(context.exception))
        mock_release.assert_not_called()
        mock_tail.assert_not_called()

    # ========== _check_content_quality 方法测试 ==========

    @mock.patch("core.monitor.api.bk_monitor.report_event")
    def test_check_content_quality_no_issues(self, mock_report_event):
        """测试正常内容不上报事件"""
        self.handler._check_content_quality("这是一段正常的报告内容，包含详细的分析说明，足够长度。")
        mock_report_event.assert_not_called()

    @mock.patch("core.monitor.api.bk_monitor.report_event")
    def test_check_content_quality_empty_content(self, mock_report_event):
        """测试空内容上报 empty 事件并抛出 ContentQualityError"""
        from services.web.risk.constants import ContentQualityError

        with self.assertRaises(ContentQualityError) as ctx:
            self.handler._check_content_quality("")
        # 验证异常中包含 issues
        self.assertEqual(len(ctx.exception.issues), 1)
        self.assertEqual(ctx.exception.issues[0].issue_type, "empty")
        # 验证上报事件
        mock_report_event.assert_called_once()
        call_args = mock_report_event.call_args[0][0]
        event_data = call_args["data"][0]
        self.assertEqual(event_data["dimension"]["issue_type"], "empty")
        self.assertEqual(event_data["dimension"]["risk_id"], self.risk.risk_id)

    @mock.patch("core.monitor.api.bk_monitor.report_event")
    def test_check_content_quality_multiple_issues(self, mock_report_event):
        """测试多种质量问题分别上报并抛出 ContentQualityError"""
        from services.web.risk.constants import ContentQualityError

        content = "[AI生成失败: x] 正在思考..."
        with self.assertRaises(ContentQualityError) as ctx:
            self.handler._check_content_quality(content)
        # 验证异常中包含 2 个 issues
        self.assertEqual(len(ctx.exception.issues), 2)
        # ai_error + ai_thinking = 2 次上报（内容长度 > REPORT_CONTENT_MIN_LENGTH 不触发 too_short）
        self.assertEqual(mock_report_event.call_count, 2)
        # 验证上报的 issue_type 维度
        reported_issue_types = {
            call[0][0]["data"][0]["dimension"]["issue_type"] for call in mock_report_event.call_args_list
        }
        self.assertEqual(reported_issue_types, {"ai_error", "ai_thinking"})

    @mock.patch("core.monitor.api.bk_monitor.report_event")
    def test_check_content_quality_report_event_failure(self, mock_report_event):
        """测试上报失败时仍然抛出 ContentQualityError（上报失败不影响质量判定）"""
        from core.exceptions import ApiRequestError
        from services.web.risk.constants import ContentQualityError

        mock_report_event.side_effect = ApiRequestError("上报失败")
        # 上报虽然失败，但质量问题仍然存在，应抛出 ContentQualityError
        with self.assertRaises(ContentQualityError):
            self.handler._check_content_quality("")


class TestRiskReportLifecycleInvariants(TestCase):
    """覆盖统一生命周期核心验收场景：唯一补跑交接、退避轮询连续、手动防覆盖、TTL 与异常恢复。"""

    def setUp(self):
        self.strategy = Strategy.objects.create(
            strategy_id=300,
            strategy_name="Lifecycle Strategy",
            report_enabled=True,
            report_auto_render=True,
            report_config={"template": "default"},
        )
        self.risk = Risk.objects.create(
            risk_id="test_lifecycle_001",
            strategy=self.strategy,
            raw_event_id="evt_lifecycle_001",
            event_time=datetime.datetime.now(),
            auto_generate_report=True,
        )
        self.lock_key = RISK_RENDER_LOCK_KEY.format(risk_id=self.risk.risk_id)
        self.latest_time_key = RISK_EVENT_LATEST_TIME_KEY.format(risk_id=self.risk.risk_id)
        self.last_success_key = RISK_RENDER_LAST_SUCCESS_TIME_KEY.format(risk_id=self.risk.risk_id)
        cache.delete(self.lock_key)
        cache.delete(self.latest_time_key)
        cache.delete(self.last_success_key)

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_existing_followup_prevents_old_retry_from_duplicate_scheduling_or_ai_call(
        self, mock_render_content, mock_apply_async
    ):
        """场景 1：B 为新事件 C 原子交接了补跑 D 后，旧任务 A 恢复时直接退出，绝不重复投递或调用 AI。"""
        base_time = 2000.0
        task_b = "task-b"
        task_a = "task-a"

        cache.set(self.lock_key, task_b)
        cache.set(self.latest_time_key, base_time + 5)  # B 渲染期间收到事件 C
        mock_render_content.return_value = "Report from B"

        RiskReportHandler(risk_id=self.risk.risk_id, task_id=task_b, task_start_time=base_time).run()

        # B 已将锁原子交接给唯一补跑任务 D
        mock_apply_async.assert_called_once()
        task_d = mock_apply_async.call_args.kwargs["kwargs"]["task_id"]
        self.assertEqual(cache.get(self.lock_key), task_d)

        # 旧退避任务 A 在补跑 D 开始前恢复：锁已属 D，A 不调用 AI、不重复投递、不破坏 D 的锁
        mock_render_content.reset_mock()
        mock_apply_async.reset_mock()
        render_risk_report(risk_id=self.risk.risk_id, task_id=task_a)

        mock_render_content.assert_not_called()
        mock_apply_async.assert_not_called()
        self.assertEqual(cache.get(self.lock_key), task_d)

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    @mock.patch("services.web.risk.tasks.render_risk_report.retry")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_report_generating_stays_true_across_backoff_and_followup_until_terminal(
        self, mock_render_content, mock_retry, mock_apply_async
    ):
        """场景 2：从首次调度 -> 限流退避 -> 补跑排队全程保持生成中，最终无新事件才结束轮询。"""
        from celery.exceptions import Retry

        from services.web.risk.handlers.report import schedule_render_task

        t0 = datetime.datetime.now().timestamp()
        first_task_id = schedule_render_task(self.risk.risk_id, event_time=t0, delay=300)
        self.assertIsNotNone(first_task_id)
        self.assertEqual(cache.get(self.lock_key), first_task_id)

        # 连续到达的新事件仅合并水位，不重复入队
        self.assertIsNone(schedule_render_task(self.risk.risk_id, event_time=t0 + 10, delay=300))
        mock_apply_async.assert_called_once()

        # 第 1 次尝试遇限流退避：锁保持且不断链（详情接口 report_generating 仍为 True）
        mock_render_content.side_effect = AgentRateLimited(AIAgentCode.AUDIT_REPORT)
        mock_retry.side_effect = Retry("rate limited")
        with self.assertRaises(Retry):
            render_risk_report(risk_id=self.risk.risk_id, task_id=first_task_id)
        self.assertEqual(cache.get(self.lock_key), first_task_id)
        retry_headers = mock_retry.call_args.kwargs["headers"]

        # 退避期间再来更新事件，重投成功落库后原子交接给补跑任务（仍保持生成中）
        schedule_render_task(self.risk.risk_id, event_time=t0 + 5000, delay=300)
        mock_render_content.side_effect = None
        mock_render_content.return_value = "First completed report"
        render_risk_report.push_request(id="celery-lifecycle-1", retries=1, headers=retry_headers)
        try:
            render_risk_report(risk_id=self.risk.risk_id, task_id=first_task_id)
        finally:
            render_risk_report.pop_request()

        self.assertEqual(mock_apply_async.call_count, 2)
        followup_task_id = mock_apply_async.call_args.kwargs["kwargs"]["task_id"]
        self.assertEqual(cache.get(self.lock_key), followup_task_id)

        # 补跑任务在 t0+6000 完成后再无新事件，锁最终释放，前端结束轮询
        mock_render_content.return_value = "Final latest report"
        RiskReportHandler(risk_id=self.risk.risk_id, task_id=followup_task_id, task_start_time=t0 + 6000).run()
        self.assertIsNone(cache.get(self.lock_key))
        self.assertEqual(RiskReport.objects.get(risk_id=self.risk.risk_id).content, "Final latest report")

    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_manual_switch_cancels_lock_and_blocks_in_flight_auto_write(self, mock_render_content):
        """场景 3：渲染期间用户切为手动报告并保存后，撤锁且在途自动任务不能覆盖手动内容。"""
        from services.web.risk.handlers.report import cancel_pending_render

        task_id = "in-flight-auto"
        cache.set(self.lock_key, task_id)

        def render_while_user_switches_manual(*args, **kwargs):
            RiskReport.objects.create(risk=self.risk, content="Manual edited content", status=RiskReportStatus.MANUAL)
            self.risk.auto_generate_report = False
            self.risk.save(update_fields=["auto_generate_report"])
            cancel_pending_render(self.risk.risk_id)
            return "Stale auto content"

        mock_render_content.side_effect = render_while_user_switches_manual
        render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        self.assertIsNone(cache.get(self.lock_key))
        report = RiskReport.objects.get(risk_id=self.risk.risk_id)
        self.assertEqual(report.content, "Manual edited content")
        self.assertEqual(report.status, RiskReportStatus.MANUAL)

    def test_ttl_covers_hard_time_limit_and_retry_deadline(self):
        """场景 4：锁 TTL 严格大于单次硬时限（1860s），事件水位 TTL 覆盖排队 + 重试 deadline + 硬时限。"""
        from django.conf import settings

        from services.web.risk.handlers.report import _event_state_ttl, _render_lock_ttl

        hard_time_limit = settings.RENDER_TASK_TIMEOUT + 60
        self.assertGreater(_render_lock_ttl(), hard_time_limit)
        self.assertGreater(_render_lock_ttl(countdown=300), hard_time_limit + 300)
        self.assertGreater(
            _event_state_ttl(),
            settings.RENDER_TASK_TIMEOUT + settings.AI_AGENT_TASK_RETRY_DEADLINE_SECONDS + settings.RENDER_TASK_DELAY,
        )

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    def test_broker_enqueue_failure_rolls_back_lock_for_recovery(self, mock_apply_async):
        """场景 5a：首次调度或尾部交接投递 MQ 失败时自动回滚锁，不留幽灵锁，后续可恢复。"""
        from services.web.risk.handlers.report import schedule_render_task

        # 首次调度投递失败
        mock_apply_async.side_effect = RuntimeError("broker unavailable")
        with self.assertRaises(RuntimeError):
            schedule_render_task(self.risk.risk_id, event_time=4000.0, delay=300)
        self.assertIsNone(cache.get(self.lock_key))
        self.assertEqual(cache.get(self.latest_time_key), 4000.0)

        # 恢复后重新调度可顺利拿锁
        mock_apply_async.side_effect = None
        recovered_task_id = schedule_render_task(self.risk.risk_id, event_time=4010.0, delay=300)
        self.assertIsNotNone(recovered_task_id)
        self.assertEqual(cache.get(self.lock_key), recovered_task_id)

        # 尾部交接投递失败时也回滚刚交接的锁
        cache.set(self.latest_time_key, 5000.0)
        mock_apply_async.side_effect = RuntimeError("broker unavailable")
        handler = RiskReportHandler(risk_id=self.risk.risk_id, task_id=recovered_task_id, task_start_time=4010.0)
        self.assertFalse(handler._handle_tail_trigger())
        self.assertIsNone(cache.get(self.lock_key))

    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_hard_time_limit_releases_only_owned_lock(self, mock_render_content):
        """场景 5b：遭遇 TimeLimitExceeded 时仅释放自己的锁；若锁已被新任务持有则绝不误删。"""
        from celery.exceptions import TimeLimitExceeded

        # 仍持锁时触发硬超时：释放自己的锁，允许后续任务恢复
        task_id = "timeout-owner"
        cache.set(self.lock_key, task_id)
        mock_render_content.side_effect = TimeLimitExceeded("1860s exceeded")
        with self.assertRaises(TimeLimitExceeded):
            render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)
        self.assertIsNone(cache.get(self.lock_key))

        # 执行中锁被新任务接管后再触发硬超时：绝不误删新任务的锁
        def steal_lock_and_timeout(*args, **kwargs):
            cache.set(self.lock_key, "newer-owner")
            raise TimeLimitExceeded("1860s exceeded")

        cache.set(self.lock_key, task_id)
        mock_render_content.side_effect = steal_lock_and_timeout
        with self.assertRaises(TimeLimitExceeded):
            render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)
        self.assertEqual(cache.get(self.lock_key), "newer-owner")

    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_queued_task_recovers_after_lock_ttl_expiry_without_breaking_manual_or_superseded(
        self, mock_render_content
    ):
        """P1：排队超时导致锁自然过期后，合法任务可重新认领并落库；但切手动或已被覆盖时拒绝恢复。"""
        base_time = datetime.datetime.now().timestamp()
        cache.delete(self.lock_key)  # 模拟排队超 40 分钟锁自然过期
        cache.set(self.latest_time_key, base_time - 10)
        mock_render_content.return_value = "Recovered after queue backlog"

        render_risk_report(risk_id=self.risk.risk_id, task_id="queued-task-1")
        self.assertEqual(RiskReport.objects.get(risk_id=self.risk.risk_id).content, "Recovered after queue backlog")

        # 若该事件已被覆盖（latest_event_time <= last_success_time），旧任务锁过期后不再重跑
        mock_render_content.reset_mock()
        cache.delete(self.lock_key)
        render_risk_report(risk_id=self.risk.risk_id, task_id="queued-task-dup")
        mock_render_content.assert_not_called()

        # 若已切换为手动报告，即便存在新事件水位也不允许恢复认领
        RiskReport.objects.filter(risk_id=self.risk.risk_id).update(status=RiskReportStatus.MANUAL, content="Manual")
        cache.set(self.latest_time_key, base_time + 1000)
        cache.delete(self.lock_key)
        render_risk_report(risk_id=self.risk.risk_id, task_id="queued-task-manual")
        mock_render_content.assert_not_called()
        self.assertIsNone(cache.get(self.lock_key))

    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    def test_finalize_double_check_schedules_event_arriving_before_lock_release(self, mock_apply_async):
        """P2：_handle_tail_trigger 判断无新事件后、_release_lock 前新事件到达，放锁后复查能兜底补跑。"""
        base_time = datetime.datetime.now().timestamp()
        task_id = "race-release-task"
        cache.set(self.lock_key, task_id)
        cache.set(self.latest_time_key, base_time - 5)
        handler = RiskReportHandler(risk_id=self.risk.risk_id, task_id=task_id, task_start_time=base_time)

        orig_release = handler._release_lock

        def release_after_late_event():
            # 模拟在 _handle_tail_trigger 读完水位后、锁释放前到达了新事件
            cache.set(self.latest_time_key, base_time + 50)
            return orig_release()

        with mock.patch.object(handler, "_release_lock", side_effect=release_after_late_event):
            handler.finalize(allow_tail_trigger=True)

        mock_apply_async.assert_called_once()
        self.assertEqual(mock_apply_async.call_args.kwargs["kwargs"]["risk_id"], self.risk.risk_id)
        self.assertEqual(cache.get(self.lock_key), mock_apply_async.call_args.kwargs["kwargs"]["task_id"])

    def test_prepare_retry_touches_event_ttl_without_overwriting_value(self):
        """P2：prepare_retry 仅通过 cache.touch 刷新事件水位 TTL，绝不回写旧值覆盖并发新事件。"""
        task_id = "retry-touch-task"
        cache.set(self.lock_key, task_id)
        cache.set(self.latest_time_key, 5000.0)
        handler = RiskReportHandler(risk_id=self.risk.risk_id, task_id=task_id)

        with mock.patch("services.web.risk.handlers.report.cache.touch", wraps=cache.touch) as mock_touch:
            self.assertTrue(handler.prepare_retry(countdown=15))

        mock_touch.assert_called_once()
        self.assertEqual(mock_touch.call_args.args[0], self.latest_time_key)
        self.assertEqual(cache.get(self.latest_time_key), 5000.0)

    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_first_render_recovers_when_both_lock_and_event_watermark_expired(self, mock_render_content):
        """首次排队超 125 分钟导致锁和事件水位均过期时，未生成过报告的有效首次任务仍可认领并生成报告。"""
        cache.delete(self.lock_key)
        cache.delete(self.latest_time_key)
        cache.delete(self.last_success_key)
        mock_render_content.return_value = "First report after long queue"

        render_risk_report(risk_id=self.risk.risk_id, task_id="first-expired-task")

        mock_render_content.assert_called_once()
        self.assertEqual(RiskReport.objects.get(risk_id=self.risk.risk_id).content, "First report after long queue")

        # 已生成过报告后，再收到锁与水位皆空的旧任务时拒绝重跑
        mock_render_content.reset_mock()
        cache.delete(self.lock_key)
        cache.delete(self.latest_time_key)
        render_risk_report(risk_id=self.risk.risk_id, task_id="stale-after-first")
        mock_render_content.assert_not_called()

        # 切换手动报告后，即便从未产生过 last_success_time 且水位为空也绝不认领
        RiskReport.objects.filter(risk_id=self.risk.risk_id).update(status=RiskReportStatus.MANUAL, content="Manual")
        cache.delete(self.lock_key)
        cache.delete(self.latest_time_key)
        cache.delete(self.last_success_key)
        render_risk_report(risk_id=self.risk.risk_id, task_id="stale-manual-expired")
        mock_render_content.assert_not_called()
        self.assertEqual(RiskReport.objects.get(risk_id=self.risk.risk_id).content, "Manual")

    @mock.patch("services.web.risk.tasks.render_risk_report.retry")
    @mock.patch("services.web.risk.tasks.render_risk_report.apply_async")
    @mock.patch("services.web.risk.handlers.report.render_risk_report_content")
    def test_tail_handover_broker_failure_restores_claim_and_retries(
        self, mock_render_content, mock_apply_async, mock_retry
    ):
        """P2：正常渲染后尾部交接投递 Broker 失败时，应回退锁给当前任务并触发报告级重试，不吞异常丢事件。"""
        from celery.exceptions import Retry

        base_time = datetime.datetime.now().timestamp()
        task_id = "tail-retry-task"
        cache.set(self.lock_key, task_id)
        cache.set(self.latest_time_key, base_time + 100)
        mock_render_content.return_value = "Rendered content before handover error"
        mock_apply_async.side_effect = RuntimeError("broker temporarily down")
        mock_retry.side_effect = Retry("retry handover")

        with self.assertRaises(Retry):
            render_risk_report(risk_id=self.risk.risk_id, task_id=task_id)

        mock_retry.assert_called_once()
        # 锁已回退并续期到原任务名下，等待重投再次交接
        self.assertEqual(cache.get(self.lock_key), task_id)
