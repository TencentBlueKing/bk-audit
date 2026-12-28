"""策略 Flow 观察提示不重复拼接平台反馈。"""

from unittest import TestCase

from services.web.bkbase.constants import BKBASE_V4_MAX_POLLS, flow_max_polls
from services.web.bkbase.flow_operation import flow_observation_message


class FlowObservationMessageTest(TestCase):
    def test_strategy_budget_is_independent_of_other_resources(self):
        self.assertEqual(BKBASE_V4_MAX_POLLS, 60)
        for value in ("600", "", "invalid", "-1", "0"):
            self.assertEqual(flow_max_polls(value), 120)
        self.assertEqual(flow_max_polls("61"), 13)

    def test_keeps_platform_reason(self):
        self.assertEqual(flow_observation_message("应用失败", "  集群不可用  "), "应用失败：集群不可用")

    def test_deduplicates_reason(self):
        self.assertEqual(flow_observation_message("应用失败：集群不可用", "集群不可用"), "应用失败：集群不可用")
        self.assertEqual(flow_observation_message("应用失败", "应用失败：集群不可用"), "应用失败：集群不可用")

    def test_missing_reason_does_not_invent_failure(self):
        self.assertEqual(flow_observation_message("结果未确认", None), "结果未确认")
