# -*- coding: utf-8 -*-
"""
AIProvider 缓存功能单元测试
"""

from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone
from jinja2 import nodes

from api.bk_plugins_ai_agent.exceptions import AgentRateLimited
from api.constants import AIAgentCode
from services.web.risk.constants import AI_ERROR_PREFIX, AI_ERROR_SUFFIX
from services.web.risk.models import Risk
from services.web.risk.report.providers import AIProvider
from services.web.risk.tasks import render_ai_variable
from services.web.strategy_v2.models import Strategy, StrategyTool
from services.web.tool.models import Tool

from .constants import MOCK_AI_RESPONSE, MOCK_AI_VARIABLES_CONFIG


class TestAIProvider(TestCase):
    """测试AIProvider"""

    def test_get_ai_content(self):
        """测试获取AI生成内容"""

        # 使用ai_executor参数注入mock执行器
        def mock_executor(prompt):
            return MOCK_AI_RESPONSE["content"]

        provider = AIProvider(
            context={"risk_id": "123"}, ai_variables_config=MOCK_AI_VARIABLES_CONFIG, ai_executor=mock_executor
        )
        result = provider.get(name="summary")
        self.assertIn("2025年12月17日", result)

    def test_get_ai_content_no_prompt(self):
        """测试AI变量未配置prompt的情况"""
        provider = AIProvider(context={"risk_id": "123"}, ai_variables_config=[])
        result = provider.get(name="unknown_var")
        self.assertIn("未配置prompt", result)

    def test_match_getattr_node(self):
        """测试AIProvider的match方法匹配属性访问节点"""
        from jinja2 import Environment

        provider = AIProvider(context={}, key="ai")
        env = Environment()

        # 测试匹配 ai.summary
        ast = env.parse("{{ ai.summary }}")
        output_node = ast.body[0]
        getattr_node = output_node.nodes[0]

        result = provider.match(getattr_node)
        self.assertTrue(result.matched)
        self.assertEqual(result.original_expr, "ai.summary")
        self.assertIs(result.provider, provider)
        self.assertEqual(result.node_type, nodes.Getattr)
        self.assertEqual(result.call_args["name"], "ai.summary")  # 完整变量表达式

    def test_match_wrong_provider_key(self):
        """测试AIProvider的match方法不匹配错误的provider_key"""
        from jinja2 import Environment

        provider = AIProvider(context={}, key="ai")
        env = Environment()

        # 测试不匹配 other.summary
        ast = env.parse("{{ other.summary }}")
        output_node = ast.body[0]
        getattr_node = output_node.nodes[0]

        result = provider.match(getattr_node)
        self.assertFalse(result.matched)


class TestAIProviderCache(TestCase):
    """测试 AIProvider 缓存功能"""

    def setUp(self):
        # 创建测试策略
        self.strategy = Strategy.objects.create(
            strategy_id=8888,
            strategy_name="Test Strategy for Cache",
            namespace="default",
        )

        # 创建测试风险
        now = timezone.now()
        self.risk = Risk.objects.create(
            risk_id="cache_test_risk_001",
            strategy_id=self.strategy.strategy_id,
            raw_event_id="raw_event_cache_001",
            event_time=now - timedelta(hours=1),
            event_end_time=now,
        )

        # 创建测试工具
        self.tool = Tool.objects.create(
            uid="test_tool_uid_001",
            name="Test Tool",
            namespace="default",
            tool_type="data_search",
            version=1,
            config={},
        )

        # 关联策略和工具
        self.strategy_tool = StrategyTool.objects.create(
            strategy=self.strategy,
            tool_uid=self.tool.uid,
            tool_version=1,
            field_name="test_field",
            field_source="data",
        )

    def tearDown(self):
        StrategyTool.objects.filter(strategy=self.strategy).delete()
        Tool.objects.filter(uid="test_tool_uid_001").delete()
        Risk.objects.filter(risk_id="cache_test_risk_001").delete()
        Strategy.objects.filter(strategy_id=8888).delete()

    def test_cache_disabled_by_default(self):
        """测试缓存默认关闭"""
        provider = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=[],
        )

        self.assertFalse(provider.enable_cache)

    def test_cache_enabled(self):
        """测试缓存启用"""
        provider = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=[],
            enable_cache=True,
        )

        self.assertTrue(provider.enable_cache)

    @mock.patch("services.web.risk.report.providers.api.bk_plugins_ai_audit_report.chat_completion")
    def test_execute_ai_agent_uses_strategy_updated_by(self, mock_chat_completion):
        Strategy.objects.filter(strategy_id=self.strategy.strategy_id).update(updated_by="alice")
        mock_chat_completion.return_value = "AI response"
        provider = AIProvider(context={"risk_id": self.risk.risk_id}, ai_variables_config=[])

        provider._execute_ai_agent("test prompt")

        self.assertEqual(mock_chat_completion.call_args.kwargs["user"], "alice")

    @mock.patch("services.web.risk.report.providers.api.bk_plugins_ai_audit_report.chat_completion")
    def test_execute_ai_agent_falls_back_to_admin_without_strategy_updated_by(self, mock_chat_completion):
        mock_chat_completion.return_value = "AI response"
        provider = AIProvider(context={"risk_id": self.risk.risk_id}, ai_variables_config=[])

        provider._execute_ai_agent("test prompt")

        self.assertEqual(mock_chat_completion.call_args.kwargs["user"], "admin")

    @override_settings(REPORT_PROVIDER_MAX_RETRIES=2, REPORT_PROVIDER_RETRY_DELAY=0)
    @mock.patch("services.web.risk.report.providers.api.bk_plugins_ai_audit_report.chat_completion")
    def test_execute_ai_agent_retries_transient_error(self, mock_chat_completion):
        mock_chat_completion.side_effect = [Exception("temporary"), "AI response"]
        provider = AIProvider(context={"risk_id": self.risk.risk_id}, ai_variables_config=[])

        result = provider._execute_ai_agent("test prompt")

        self.assertEqual(result, "AI response")
        self.assertEqual(mock_chat_completion.call_count, 2)

    @override_settings(REPORT_PROVIDER_MAX_RETRIES=2, REPORT_PROVIDER_RETRY_DELAY=0)
    @mock.patch("services.web.risk.report.providers.api.bk_plugins_ai_audit_report.chat_completion")
    def test_execute_ai_agent_returns_error_after_retries(self, mock_chat_completion):
        mock_chat_completion.side_effect = Exception("persistent")
        provider = AIProvider(context={"risk_id": self.risk.risk_id}, ai_variables_config=[])

        result = provider._execute_ai_agent("test prompt")

        self.assertIn(AI_ERROR_PREFIX, result)
        self.assertEqual(mock_chat_completion.call_count, settings.REPORT_PROVIDER_MAX_RETRIES + 1)

    @override_settings(REPORT_PROVIDER_MAX_RETRIES=2, REPORT_PROVIDER_RETRY_DELAY=0)
    @mock.patch("services.web.risk.report.providers.api.bk_plugins_ai_audit_report.chat_completion")
    def test_execute_ai_agent_does_not_retry_rate_limited(self, mock_chat_completion):
        mock_chat_completion.side_effect = AgentRateLimited(AIAgentCode.AUDIT_REPORT)
        provider = AIProvider(context={"risk_id": self.risk.risk_id}, ai_variables_config=[])

        with self.assertRaises(AgentRateLimited):
            provider._execute_ai_agent("test prompt")

        mock_chat_completion.assert_called_once()

    @override_settings(AI_AGENT_TASK_MAX_RETRIES=0)
    @mock.patch("services.web.risk.report.providers.api.bk_plugins_ai_audit_report.chat_completion")
    def test_render_ai_variable_uses_global_limit_and_propagates_rejection(self, mock_chat_completion):
        mock_chat_completion.side_effect = AgentRateLimited(AIAgentCode.AUDIT_REPORT)

        with self.assertRaises(AgentRateLimited):
            render_ai_variable(
                risk_id=self.risk.risk_id,
                ai_variables=[{"name": "ai.summary", "prompt_template": "生成摘要"}],
            )

        self.assertTrue(mock_chat_completion.call_args.kwargs["_enable_agent_rate_limit"])

    def test_generate_cache_key_contains_risk_id(self):
        """测试缓存 key 包含 risk_id"""
        provider = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=[],
            enable_cache=True,
        )

        cache_key = provider._cache_key_prefix

        # _generate_cache_key 只返回业务相关的 key 部分
        # UsingCache 会自动拼接 key_prefix 和 cache_type.key（ai_provider）
        self.assertIn(self.risk.risk_id, cache_key)

    def test_generate_cache_key_contains_strategy_updated_at(self):
        """测试缓存 key 包含策略更新时间"""
        # 更新策略
        self.strategy.updated_at = timezone.now()
        self.strategy.save()

        provider = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=[],
            enable_cache=True,
        )

        cache_key = provider._cache_key_prefix

        # 验证包含时间戳格式
        self.assertRegex(cache_key, r"\d{14}")

    def test_generate_cache_key_contains_tools_updated_at(self):
        """测试缓存 key 包含工具更新时间"""
        # 更新工具
        self.tool.updated_at = timezone.now()
        self.tool.save()

        provider = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=[],
            enable_cache=True,
        )

        cache_key = provider._cache_key_prefix

        # 验证 key 不为空
        self.assertTrue(len(cache_key) > 20)

    @mock.patch("services.web.risk.handlers.event_provider_sql.GlobalMetaConfig.get")
    @mock.patch("services.web.risk.report.providers.bkbase_query.query_sync")
    def test_get_event_count(self, mock_query, mock_config_get):
        """测试获取事件数量"""
        mock_query.return_value = {"list": [{"count": 100}]}
        # 事件结果表 ID 由全局配置读取，测试环境未配置时为空；
        # 表名需满足标识符白名单，此处 mock 为合法表名。
        mock_config_get.return_value = "591_test_event_rt"

        provider = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=[],
            enable_cache=True,
        )

        count = provider._get_event_count(self.risk)

        self.assertEqual(count, 100)
        self.assertEqual(mock_query.call_args.kwargs["scene"], "risk_report_event_count")

    @mock.patch("services.web.risk.report.providers.api.bk_base.query_sync")
    def test_get_event_count_error_returns_zero(self, mock_query):
        """测试获取事件数量失败返回 0"""
        mock_query.side_effect = Exception("Query failed")

        provider = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=[],
            enable_cache=True,
        )

        count = provider._get_event_count(self.risk)

        self.assertEqual(count, 0)

    def test_cache_write_trigger_success(self):
        """测试成功结果触发缓存写入"""
        provider = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=[],
            enable_cache=True,
        )

        self.assertTrue(provider._cache_write_trigger("valid result"))

    def test_cache_write_trigger_failure(self):
        """测试失败结果不触发缓存写入"""
        provider = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=[],
            enable_cache=True,
        )

        self.assertFalse(provider._cache_write_trigger(f"{AI_ERROR_PREFIX}error{AI_ERROR_SUFFIX}"))
        self.assertFalse(provider._cache_write_trigger(""))
        self.assertFalse(provider._cache_write_trigger(None))

    def test_generate_cache_key_unknown_when_risk_not_found(self):
        """测试 Risk 不存在时缓存 key 为 unknown"""
        provider = AIProvider(
            context={"risk_id": "non_existent_risk_id_12345"},
            ai_variables_config=[],
            enable_cache=True,
        )

        cache_key = provider._cache_key_prefix
        self.assertEqual(cache_key, "unknown")

    def test_get_tools_max_updated_at_empty_when_no_tools(self):
        """测试策略无关联工具时返回空字符串"""
        # 删除工具关联
        StrategyTool.objects.filter(strategy=self.strategy).delete()

        provider = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=[],
            enable_cache=True,
        )

        result = provider._get_tools_max_updated_at(self.strategy.strategy_id)
        self.assertEqual(result, "")

    def test_get_strategy_updated_at_empty_when_no_strategy(self):
        """测试 Risk 无关联策略时返回空字符串"""
        provider = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=[],
            enable_cache=True,
        )

        # 创建一个 mock Risk 对象，strategy 为 None
        mock_risk = mock.MagicMock()
        mock_risk.strategy = None

        # 当策略不存在时应返回空字符串
        result = provider._get_strategy_updated_at(mock_risk)
        self.assertEqual(result, "")

    def test_get_strategy_updated_at_empty_when_no_updated_at(self):
        """测试策略存在但 updated_at 为空时返回空字符串"""
        provider = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=[],
            enable_cache=True,
        )

        # 创建一个 mock Risk 对象，strategy 存在但 updated_at 为 None
        mock_risk = mock.MagicMock()
        mock_risk.strategy = mock.MagicMock()
        mock_risk.strategy.updated_at = None

        # 当 updated_at 为空时应返回空字符串
        result = provider._get_strategy_updated_at(mock_risk)
        self.assertEqual(result, "")

    @mock.patch("services.web.risk.report.providers.check_and_report_quality", return_value=[])
    @mock.patch("services.web.risk.report.providers.api.bk_plugins_ai_audit_report.chat_completion")
    @mock.patch("services.web.risk.report.providers.api.bk_base.query_sync")
    def test_cache_hit_skips_api_call(self, mock_bkbase_query, mock_chat_completion, _mock_quality):
        """测试缓存命中时不重复调用 AI API"""
        from django.core.cache import cache

        cache.clear()

        mock_bkbase_query.return_value = {"list": [{"count": 10}]}
        mock_chat_completion.return_value = "这是 AI 生成的内容"
        ai_variables = [{"name": "ai.test_cache", "prompt_template": "测试缓存"}]

        provider1 = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=ai_variables,
            enable_cache=True,
        )
        result1 = provider1.get(name="test_cache")
        self.assertEqual(mock_chat_completion.call_count, 1)
        self.assertIn("AI 生成的内容", result1)

        provider2 = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=ai_variables,
            enable_cache=True,
        )
        result2 = provider2.get(name="test_cache")
        self.assertEqual(mock_chat_completion.call_count, 1)
        self.assertEqual(result1, result2)
        cache.clear()

    @mock.patch("services.web.risk.report.providers.check_and_report_quality", return_value=[])
    @mock.patch("services.web.risk.report.providers.api.bk_plugins_ai_audit_report.chat_completion")
    @mock.patch("services.web.risk.report.providers.api.bk_base.query_sync")
    def test_cache_invalidation_on_event_count_change(self, mock_bkbase_query, mock_chat_completion, _mock_quality):
        """测试事件数量变化时缓存失效"""
        from django.core.cache import cache

        # 清除缓存
        cache.clear()

        ai_variables = [{"name": "ai.test_invalidation", "prompt_template": "测试失效"}]

        # 第一次调用，事件数为 10
        mock_bkbase_query.return_value = {"list": [{"count": 10}]}
        mock_chat_completion.return_value = "第一次生成"

        provider1 = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=ai_variables,
            enable_cache=True,
        )
        provider1.get(name="test_invalidation")  # 第一次调用
        self.assertEqual(mock_chat_completion.call_count, 1)

        # 第二次调用，事件数变为 20（缓存应失效）
        mock_bkbase_query.return_value = {"list": [{"count": 20}]}
        mock_chat_completion.return_value = "第二次生成"

        provider2 = AIProvider(
            context={"risk_id": self.risk.risk_id},
            ai_variables_config=ai_variables,
            enable_cache=True,
        )
        provider2.get(name="test_invalidation")  # 第二次调用

        # 验证因为事件数变化，API 被再次调用
        self.assertEqual(mock_chat_completion.call_count, 2)

        # 清理缓存
        cache.clear()


class TestAIProviderQualityCheck(TestCase):
    """测试 AIProvider 内部质量检测功能"""

    def test_get_calls_quality_check(self):
        """测试 get() 方法调用质量检测"""
        provider = AIProvider(
            context={"risk_id": "quality_test_001"},
            ai_variables_config=MOCK_AI_VARIABLES_CONFIG,
            ai_executor=lambda prompt: "正常的 AI 生成内容，足够长度的报告。",
        )

        with mock.patch.object(provider, "_check_and_report_result_quality") as mock_quality:
            result = provider.get(name="summary")

        self.assertEqual(result, "正常的 AI 生成内容，足够长度的报告。")
        mock_quality.assert_called_once_with("正常的 AI 生成内容，足够长度的报告。")

    def test_get_quality_check_on_error_result(self):
        """测试 AI 返回错误结果时 get() 也会调用质量检测"""
        error_content = f"{AI_ERROR_PREFIX}连接超时{AI_ERROR_SUFFIX}"
        provider = AIProvider(
            context={"risk_id": "quality_test_002"},
            ai_variables_config=MOCK_AI_VARIABLES_CONFIG,
            ai_executor=lambda prompt: error_content,
        )

        with mock.patch.object(provider, "_check_and_report_result_quality") as mock_quality:
            result = provider.get(name="summary")

        self.assertIn(AI_ERROR_PREFIX, result)
        mock_quality.assert_called_once()

    def test_execute_ai_agent_does_not_call_quality_check(self):
        """测试 _execute_ai_agent 不再直接调用质量检测（由 get() 负责）"""
        provider = AIProvider(
            context={"risk_id": "quality_test_001b"},
            ai_variables_config=MOCK_AI_VARIABLES_CONFIG,
            ai_executor=lambda prompt: "正常的 AI 生成内容。",
        )

        with mock.patch.object(provider, "_check_and_report_result_quality") as mock_quality:
            result = provider._execute_ai_agent("测试 prompt")

        self.assertEqual(result, "正常的 AI 生成内容。")
        mock_quality.assert_not_called()

    @mock.patch("services.web.risk.report.providers.check_and_report_quality")
    def test_check_and_report_result_quality_calls_public_function(self, mock_check):
        """测试 _check_and_report_result_quality 调用公共函数"""
        mock_check.return_value = []

        provider = AIProvider(
            context={"risk_id": "quality_test_003"},
            ai_variables_config=[],
        )

        provider._check_and_report_result_quality("测试内容")

        mock_check.assert_called_once_with(
            content="测试内容",
            risk_id="quality_test_003",
        )

    @mock.patch("services.web.risk.report.providers.check_and_report_quality")
    def test_check_and_report_result_quality_does_not_raise(self, mock_check):
        """测试质量检测发现问题时不抛异常（不阻断返回）"""
        from services.web.risk.report.quality import ContentQualityIssue

        mock_check.return_value = [
            ContentQualityIssue(issue_type="ai_error", detail="AI 错误", count=1),
        ]

        provider = AIProvider(
            context={"risk_id": "quality_test_004"},
            ai_variables_config=[],
        )

        # 不应抛出异常
        provider._check_and_report_result_quality(f"{AI_ERROR_PREFIX}错误{AI_ERROR_SUFFIX}")

    def test_get_returns_result_even_with_quality_issues(self):
        """测试即使有质量问题，get() 仍然返回结果（不阻断）"""
        error_content = f"{AI_ERROR_PREFIX}服务不可用{AI_ERROR_SUFFIX}"
        provider = AIProvider(
            context={"risk_id": "quality_test_005"},
            ai_variables_config=MOCK_AI_VARIABLES_CONFIG,
            ai_executor=lambda prompt: error_content,
        )

        with mock.patch("services.web.risk.report.providers.check_and_report_quality") as mock_check:
            mock_check.return_value = []
            result = provider.get(name="summary")

        # 即使有质量问题，结果仍然返回
        self.assertEqual(result, error_content)

    @mock.patch("services.web.risk.report.providers.check_and_report_quality")
    def test_check_and_report_result_quality_handles_none_result(self, mock_check):
        """测试 None 结果时的质量检测"""
        mock_check.return_value = []

        provider = AIProvider(
            context={"risk_id": "quality_test_006"},
            ai_variables_config=[],
        )

        provider._check_and_report_result_quality(None)

        mock_check.assert_called_once_with(
            content="",
            risk_id="quality_test_006",
        )


class TestAIProviderCapabilitySwitch(TestCase):
    """测试 AIProvider 受全局 AI 能力开关约束"""

    @override_settings(BKPAAS_MULTI_TENANT_MODE=False, FEATURE_TOGGLE={"ai_capability": "deny"})
    @mock.patch("services.web.risk.report.providers.api.bk_plugins_ai_audit_report.chat_completion")
    def test_get_skips_agent_when_ai_capability_disabled(self, mock_chat_completion):
        """AI 能力关闭时，get() 不调用 Agent，返回占位内容"""
        provider = AIProvider(
            context={"risk_id": "ai_switch_off_001"},
            ai_variables_config=MOCK_AI_VARIABLES_CONFIG,
        )
        result = provider.get(name="summary")
        mock_chat_completion.assert_not_called()
        self.assertIn("AI能力未开启", result)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=False, FEATURE_TOGGLE={"ai_capability": "available"})
    @mock.patch("services.web.risk.report.providers.api.bk_plugins_ai_audit_report.chat_completion")
    def test_get_calls_agent_when_ai_capability_enabled(self, mock_chat_completion):
        """AI 能力开启时，get() 正常调用 Agent 生成内容"""
        mock_chat_completion.return_value = MOCK_AI_RESPONSE["content"]
        provider = AIProvider(
            context={"risk_id": "ai_switch_on_001"},
            ai_variables_config=MOCK_AI_VARIABLES_CONFIG,
        )
        result = provider.get(name="summary")
        mock_chat_completion.assert_called_once()
        self.assertIn("2025年12月17日", result)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True, AI_CAPABILITY_FEATURE_OVERRIDE="deny")
    @mock.patch("services.web.risk.report.providers.api.bk_plugins_ai_audit_report.chat_completion")
    def test_multi_tenant_disabled_skips_agent(self, mock_chat_completion):
        """多租户 AI 能力关闭（实际读取 AI_CAPABILITY_FEATURE_OVERRIDE）时，不调用 Agent"""
        provider = AIProvider(
            context={"risk_id": "ai_mt_off_001"},
            ai_variables_config=MOCK_AI_VARIABLES_CONFIG,
        )
        result = provider.get(name="summary")
        mock_chat_completion.assert_not_called()
        self.assertIn("AI能力未开启", result)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True, AI_CAPABILITY_FEATURE_OVERRIDE="available")
    @mock.patch("services.web.risk.report.providers.api.bk_plugins_ai_audit_report.chat_completion")
    def test_multi_tenant_enabled_calls_agent(self, mock_chat_completion):
        """多租户 AI 能力开启（实际读取 AI_CAPABILITY_FEATURE_OVERRIDE）时，调用 Agent"""
        mock_chat_completion.return_value = MOCK_AI_RESPONSE["content"]
        provider = AIProvider(
            context={"risk_id": "ai_mt_on_001"},
            ai_variables_config=MOCK_AI_VARIABLES_CONFIG,
        )
        result = provider.get(name="summary")
        mock_chat_completion.assert_called_once()
        self.assertIn("2025年12月17日", result)

    def test_ai_executor_overrides_switch(self):
        """自定义执行器（测试注入）时忽略开关，按执行器行为返回"""

        def mock_executor(prompt):
            return "自定义执行器结果"

        provider = AIProvider(
            context={"risk_id": "ai_exec_override_001"},
            ai_variables_config=MOCK_AI_VARIABLES_CONFIG,
            ai_executor=mock_executor,
        )
        # 注入执行器时 _ai_agent_available 直接返回 True，自定义执行器应被使用
        result = provider.get(name="summary")
        self.assertEqual(result, "自定义执行器结果")
