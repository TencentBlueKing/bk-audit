# -*- coding: utf-8 -*-
"""
策略多规则校验与分派规则校验单元测试

覆盖：
- MultiRuleValidateMixin._check_rules: 发现规则校验
- MultiRuleValidateMixin._check_dispatch_rules: 分派规则校验
- 全局策略与场景策略区分逻辑
"""


from unittest.mock import patch
from uuid import uuid4

from rest_framework import serializers

from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from services.web.analyze.constants import ControlTypeChoices
from services.web.analyze.models import Control, ControlVersion
from services.web.databus.constants import COLLECTOR_PLUGIN_ID
from services.web.databus.models import CollectorPlugin
from services.web.scene.constants import BindingType, ResourceVisibilityType
from services.web.scene.filters import BindingMetadataHelper
from services.web.scene.models import Scene
from services.web.strategy_v2.constants import RiskLevel, StrategyType
from services.web.strategy_v2.models import LinkTable
from services.web.strategy_v2.serializers import (
    CreateStrategyRequestSerializer,
    MultiRuleValidateMixin,
    StrategySerializer,
)
from tests.base import TestCase
from tests.test_databus.collector.constants import PLUGIN_DATA


class TestMultiRuleMixin(MultiRuleValidateMixin, StrategySerializer):
    """测试用组合类，与生产环境 CreateStrategyRequestSerializer 的继承链一致"""

    pass


def make_dispatch_condition(field_name, operator="eq", filters=None, filter_val=""):
    """构造分派条件叶子（field 为对象结构，同发现规则 where）"""
    return {
        "field": {
            "table": "event",
            "raw_name": field_name,
            "display_name": field_name,
            "field_type": "string",
            "keys": [],
        },
        "operator": operator,
        "filters": filters or [],
        "filter": filter_val,
    }


class MultiRuleValidateMixinTest(TestCase):
    """MultiRuleValidateMixin 基础测试"""

    def setUp(self):
        super().setUp()
        self.mixin = TestMultiRuleMixin()

    def test_condition_tree_is_empty_with_none(self):
        self.assertTrue(self.mixin._condition_tree_is_empty(None))

    def test_condition_tree_is_empty_with_empty_dict(self):
        self.assertTrue(self.mixin._condition_tree_is_empty({}))

    def test_condition_tree_is_empty_with_condition(self):
        self.assertFalse(self.mixin._condition_tree_is_empty({"condition": {"field": "test"}}))

    def test_condition_tree_is_empty_with_nested_empty(self):
        self.assertTrue(self.mixin._condition_tree_is_empty({"conditions": [{"conditions": []}]}))

    def test_walk_tree_leaves_with_none(self):
        """遍历 None 应该不产生任何结果"""
        leaves = list(self.mixin._walk_tree_leaves(None))
        self.assertEqual(leaves, [])

    def test_walk_tree_leaves_with_single_leaf(self):
        """遍历单个叶子节点"""
        leaf = {"field": "status", "operator": "eq"}
        node = {"condition": leaf}
        leaves = list(self.mixin._walk_tree_leaves(node))
        self.assertEqual(len(leaves), 1)
        self.assertEqual(leaves[0], leaf)

    def test_walk_tree_leaves_with_nested_tree(self):
        """遍历嵌套条件树"""
        leaf1 = {"field": "status", "operator": "eq"}
        leaf2 = {"field": "level", "operator": "eq"}
        node = {
            "connector": "and",
            "conditions": [
                {"condition": leaf1},
                {"condition": leaf2},
            ],
        }
        leaves = list(self.mixin._walk_tree_leaves(node))
        self.assertEqual(len(leaves), 2)


class CheckRulesTest(TestCase):
    """_check_rules: 发现规则校验测试"""

    def setUp(self):
        super().setUp()
        self.mixin = TestMultiRuleMixin()
        self.valid_where = {
            "condition": {
                "field": {"table": "t", "raw_name": "f", "display_name": "f", "field_type": "string"},
                "operator": "eq",
                "filters": ["v"],
            }
        }
        self.valid_configs = {
            "select": [
                {
                    "table": "t",
                    "raw_name": "field1",
                    "display_name": "field1",
                    "field_type": "string",
                    "aggregate": None,
                },
                {
                    "table": "t",
                    "raw_name": "count",
                    "display_name": "count",
                    "field_type": "long",
                    "aggregate": "count",
                },
            ]
        }

    def test_model_strategy_rejects_rules(self):
        """模型策略不允许有发现规则"""
        attrs = {
            "strategy_type": StrategyType.MODEL.value,
            "rules": [{"rule_name": "r1", "conditions": {"where": self.valid_where}}],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_rules(attrs)
        self.assertIn("模型策略", str(cm.exception))

    def test_rule_strategy_requires_at_least_one_rule(self):
        """规则策略必须至少有一条发现规则"""
        attrs = {
            "strategy_type": StrategyType.RULE.value,
            "rules": [],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_rules(attrs)
        self.assertIn("至少配置一条", str(cm.exception))

    def test_rule_name_must_be_unique(self):
        """规则名称策略内唯一"""
        attrs = {
            "strategy_type": StrategyType.RULE.value,
            "configs": self.valid_configs,
            "rules": [
                {"rule_name": "same_name", "conditions": {"where": self.valid_where}},
                {"rule_name": "same_name", "conditions": {"where": self.valid_where}},
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_rules(attrs)
        self.assertIn("唯一", str(cm.exception))

    def test_rule_allows_empty_where_with_having(self):
        """规则 where 允许为空（需搭配 having）：空 = 不过滤明细行（全量参与聚合），命中由 having 决定"""
        configs = {
            "select": [
                {
                    "table": "t",
                    "raw_name": "count",
                    "display_name": "count",
                    "field_type": "long",
                    "aggregate": "COUNT",
                },
            ]
        }
        attrs = {
            "strategy_type": StrategyType.RULE.value,
            "configs": configs,
            "rules": [
                {
                    "rule_name": "r1",
                    "processor": [1],
                    "conditions": {
                        "where": None,
                        "having": {
                            "condition": {
                                "field": {
                                    "table": "t",
                                    "raw_name": "count",
                                    "display_name": "count",
                                    "field_type": "long",
                                    "aggregate": "COUNT",
                                },
                                "operator": "gt",
                                "filter": "5",
                            }
                        },
                    },
                },
            ],
        }
        self.assertEqual(self.mixin._check_rules(attrs), attrs)

    def test_rule_allows_empty_where_tree_with_having(self):
        """规则 where 允许为空树（connector+空conditions），需搭配 having"""
        configs = {
            "select": [
                {
                    "table": "t",
                    "raw_name": "count",
                    "display_name": "count",
                    "field_type": "long",
                    "aggregate": "COUNT",
                },
            ]
        }
        attrs = {
            "strategy_type": StrategyType.RULE.value,
            "configs": configs,
            "rules": [
                {
                    "rule_name": "r1",
                    "processor": [1],
                    "conditions": {
                        "where": {"connector": "and", "conditions": []},
                        "having": {
                            "condition": {
                                "field": {
                                    "table": "t",
                                    "raw_name": "count",
                                    "display_name": "count",
                                    "field_type": "long",
                                    "aggregate": "COUNT",
                                },
                                "operator": "gt",
                                "filter": "5",
                            }
                        },
                    },
                },
            ],
        }
        self.assertEqual(self.mixin._check_rules(attrs), attrs)

    def test_rule_rejects_empty_where_and_having(self):
        """规则 where/having 二者皆空 = 恒真规则，拒绝"""
        for empty_where in (None, {"connector": "and", "conditions": []}):
            attrs = {
                "strategy_type": StrategyType.RULE.value,
                "configs": self.valid_configs,
                "rules": [
                    {"rule_name": "r1", "conditions": {"where": empty_where}},
                ],
            }
            with self.assertRaises(serializers.ValidationError) as cm:
                self.mixin._check_rules(attrs)
            self.assertIn("同时为空", str(cm.exception))

    def test_scene_strategy_rule_requires_processor(self):
        """场景策略：发现规则处理人必填"""
        attrs = {
            "strategy_type": StrategyType.RULE.value,
            "configs": self.valid_configs,
            "rules": [{"rule_name": "r1", "conditions": {"where": self.valid_where}}],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_rules(attrs)
        self.assertIn("processor", str(cm.exception))

    def test_platform_binding_rule_allows_empty_processor(self):
        """全局策略：处理人由分派规则维护，发现规则可留空"""
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "strategy_type": StrategyType.RULE.value,
            "configs": self.valid_configs,
            "rules": [{"rule_name": "r1", "conditions": {"where": self.valid_where}}],
        }
        self.assertEqual(self.mixin._check_rules(attrs), attrs)

    def test_having_field_must_be_aggregate(self):
        """having 条件字段必须为聚合字段"""
        attrs = {
            "strategy_type": StrategyType.RULE.value,
            "configs": self.valid_configs,
            "rules": [
                {
                    "rule_name": "r1",
                    "conditions": {
                        "where": self.valid_where,
                        "having": {
                            "condition": {
                                "field": {
                                    "table": "t",
                                    "raw_name": "field1",
                                    "display_name": "field1",
                                    "field_type": "string",
                                },
                                "operator": "gt",
                                "filters": ["0"],
                            }
                        },
                    },
                },
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_rules(attrs)
        self.assertIn("聚合字段", str(cm.exception))

    def test_having_field_must_exist_in_select(self):
        """having 条件字段必须存在于策略级 select 聚合字段中"""
        attrs = {
            "strategy_type": StrategyType.RULE.value,
            "configs": self.valid_configs,
            "rules": [
                {
                    "rule_name": "r1",
                    "conditions": {
                        "where": self.valid_where,
                        "having": {
                            "condition": {
                                "field": {
                                    "table": "t",
                                    "raw_name": "nonexistent",
                                    "display_name": "nonexistent",
                                    "field_type": "long",
                                    "aggregate": "COUNT",
                                },
                                "operator": "gt",
                                "filters": ["0"],
                            }
                        },
                    },
                },
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_rules(attrs)
        self.assertIn("不存在于", str(cm.exception))

    def test_no_aggregate_fields_disallows_having(self):
        """行级配置（无聚合字段）时禁 having"""
        configs_no_agg = {
            "select": [
                {
                    "table": "t",
                    "raw_name": "field1",
                    "display_name": "field1",
                    "field_type": "string",
                    "aggregate": None,
                }
            ]
        }
        attrs = {
            "strategy_type": StrategyType.RULE.value,
            "configs": configs_no_agg,
            "rules": [
                {
                    "rule_name": "r1",
                    "conditions": {
                        "where": self.valid_where,
                        "having": {
                            "condition": {
                                "field": {
                                    "table": "t",
                                    "raw_name": "field1",
                                    "display_name": "field1",
                                    "field_type": "string",
                                    "aggregate": None,
                                },
                                "operator": "gt",
                                "filters": ["0"],
                            }
                        },
                    },
                },
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_rules(attrs)
        self.assertIn("having", str(cm.exception))

    def test_valid_multi_rules(self):
        """多规则校验通过"""
        attrs = {
            "strategy_type": StrategyType.RULE.value,
            "configs": self.valid_configs,
            "rules": [
                {
                    "rule_name": "rule_high",
                    "processor": [1],
                    "conditions": {"where": self.valid_where},
                    "risk_level": RiskLevel.HIGH.value,
                },
                {
                    "rule_name": "rule_low",
                    "processor": [1],
                    "conditions": {"where": self.valid_where},
                    "risk_level": RiskLevel.LOW.value,
                },
            ],
        }
        # 应该不抛异常
        result = self.mixin._check_rules(attrs)
        self.assertEqual(result, attrs)

    def test_manual_sql_rejects_multi_rules(self):
        """多条发现规则禁止携带手写 SQL（SQL 不保证输出 strategy_rule_id，风险侧回退首规则会破坏归因语义）"""
        attrs = {
            "strategy_type": StrategyType.RULE.value,
            "configs": self.valid_configs,
            "sql": "SELECT 1 AS event_data, 1 AS strategy_id",
            "rules": [
                {"rule_name": "rule_high", "conditions": {"where": self.valid_where}},
                {"rule_name": "rule_low", "conditions": {"where": self.valid_where}},
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_rules(attrs)
        self.assertIn("手写 SQL", str(cm.exception))

    def test_manual_sql_allows_single_rule(self):
        """单条发现规则可携带手写 SQL"""
        attrs = {
            "strategy_type": StrategyType.RULE.value,
            "configs": self.valid_configs,
            "sql": "SELECT 1 AS event_data, 1 AS strategy_id",
            "rules": [
                {"rule_name": "rule_only", "processor": [1], "conditions": {"where": self.valid_where}},
            ],
        }
        result = self.mixin._check_rules(attrs)
        self.assertEqual(result, attrs)


class CheckDispatchRulesTest(TestCase):
    """_check_dispatch_rules: 分派规则校验测试"""

    def setUp(self):
        super().setUp()
        self.scene = Scene.objects.create(name="test_dispatch_scene", description="test")
        self.other_scene = Scene.objects.create(name="test_dispatch_other_scene", description="test")
        from apps.notice.models import NoticeGroup

        self.notice_group = NoticeGroup.objects.create(
            group_name="test_dispatch_group",
            group_member=["admin"],
            notice_config=[{"msg_type": "mail"}],
        )
        BindingMetadataHelper.create_resource_binding(
            resource_id=str(self.notice_group.group_id),
            resource_type=ResourceVisibilityType.NOTICE_GROUP,
            scene_id=self.scene.scene_id,
        )
        # 使用完整的序列化器实例，因为它包含了 _validate_notice_groups 方法
        self.mixin = CreateStrategyRequestSerializer()

    def test_non_platform_binding_rejects_dispatch_rules(self):
        """非全局策略不允许配置分派规则"""
        attrs = {
            "binding_type": BindingType.SCENE_BINDING,
            "dispatch_rules": [
                {
                    "rule_name": "r1",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                }
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_dispatch_rules(attrs)
        self.assertIn("仅全局策略", str(cm.exception))

    def test_platform_binding_requires_dispatch_rules(self):
        """全局策略必须至少配置一条分派规则"""
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "dispatch_rules": [],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_dispatch_rules(attrs)
        self.assertIn("至少配置一条", str(cm.exception))

    def test_dispatch_rule_name_must_be_unique(self):
        """分派规则名称策略内唯一"""
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "dispatch_rules": [
                {
                    "rule_name": "same_name",
                    "conditions": {"condition": make_dispatch_condition("f", filters=["v"])},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
                {
                    "rule_name": "same_name",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_dispatch_rules(attrs)
        self.assertIn("唯一", str(cm.exception))

    def test_must_have_exactly_one_default_rule(self):
        """必须且仅能有一条默认分派规则"""
        # 无默认规则
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "dispatch_rules": [
                {
                    "rule_name": "r1",
                    "conditions": {"condition": make_dispatch_condition("f", filters=["v"])},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_dispatch_rules(attrs)
        self.assertIn("默认分派规则", str(cm.exception))

    def test_multiple_default_rules_rejected(self):
        """多条默认规则被拒绝"""
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "dispatch_rules": [
                {
                    "rule_name": "default1",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
                {
                    "rule_name": "default2",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_dispatch_rules(attrs)
        self.assertIn("默认分派规则", str(cm.exception))

    def test_processor_cannot_be_empty(self):
        """处理人不能为空"""
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "dispatch_rules": [
                {
                    "rule_name": "default",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_dispatch_rules(attrs)
        self.assertIn("processor", str(cm.exception))

    def test_target_scene_must_exist(self):
        """目标场景必须存在"""
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "dispatch_rules": [
                {
                    "rule_name": "default",
                    "conditions": {},
                    "target_scene_id": 99999,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_dispatch_rules(attrs)
        self.assertIn("目标场景", str(cm.exception))

    def test_notice_group_must_belong_to_target_scene(self):
        """通知组必须属于目标场景"""
        # 创建另一个场景的通知组
        from apps.notice.models import NoticeGroup

        other_group = NoticeGroup.objects.create(
            group_name="other_scene_group",
            group_member=["admin"],
            notice_config=[{"msg_type": "mail"}],
        )
        BindingMetadataHelper.create_resource_binding(
            resource_id=str(other_group.group_id),
            resource_type=ResourceVisibilityType.NOTICE_GROUP,
            scene_id=self.other_scene.scene_id,
        )
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "dispatch_rules": [
                {
                    "rule_name": "default",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [other_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_dispatch_rules(attrs)
        self.assertIn("通知组", str(cm.exception))

    def test_escalation_group_must_belong_to_target_scene(self):
        """时限配置的升级用户组必须属于目标场景（切换场景后沿用旧组 ID 应被拒绝）"""
        from apps.notice.models import NoticeGroup

        other_group = NoticeGroup.objects.create(
            group_name="escalation_other_scene_group",
            group_member=["admin"],
            notice_config=[{"msg_type": "mail"}],
        )
        BindingMetadataHelper.create_resource_binding(
            resource_id=str(other_group.group_id),
            resource_type=ResourceVisibilityType.NOTICE_GROUP,
            scene_id=self.other_scene.scene_id,
        )
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "dispatch_rules": [
                {
                    "rule_name": "default",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                    "deadline_config": {
                        "enabled": True,
                        "escalation": {
                            "enabled": True,
                            "delay": 1,
                            "unit": "day",
                            "user_group_id": other_group.group_id,
                        },
                    },
                },
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_dispatch_rules(attrs)
        self.assertIn("通知组", str(cm.exception))

    def test_escalation_group_in_target_scene_accepted(self):
        """升级用户组属于目标场景时应通过校验"""
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "dispatch_rules": [
                {
                    "rule_name": "default",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                    "deadline_config": {
                        "enabled": True,
                        "escalation": {
                            "enabled": True,
                            "delay": 1,
                            "unit": "day",
                            "user_group_id": self.notice_group.group_id,
                        },
                    },
                },
            ],
        }
        self.assertEqual(self.mixin._check_dispatch_rules(attrs), attrs)

    def test_valid_dispatch_rules(self):
        """有效的分派规则配置"""
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "dispatch_rules": [
                {
                    "rule_name": "high_risk",
                    "conditions": {"condition": make_dispatch_condition("risk_level", filters=["HIGH"])},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
                {
                    "rule_name": "default",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
            ],
        }
        result = self.mixin._check_dispatch_rules(attrs)
        self.assertEqual(result, attrs)
        # 验证 is_default 被自动设置
        self.assertFalse(result["dispatch_rules"][0]["is_default"])
        self.assertTrue(result["dispatch_rules"][1]["is_default"])

    def test_dispatch_condition_with_frontend_field_extras(self):
        """前端字段对象携带扩展属性（isEdit/selectedValue/children 等）时正常通过校验"""
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "configs": {
                "select": [
                    {
                        "table": "47_bklog_bkaudit_plugin_20250926_2ac1656e73",
                        "raw_name": "action_id",
                        "display_name": "操作ID(action_id)",
                        "field_type": "string",
                    }
                ]
            },
            "dispatch_rules": [
                {
                    "rule_name": "查看风险列表",
                    "conditions": {
                        "connector": "and",
                        "conditions": [
                            {
                                "condition": {
                                    "field": {
                                        "keys": [],
                                        "table": "47_bklog_bkaudit_plugin_20250926_2ac1656e73",
                                        "isEdit": False,
                                        "remark": "",
                                        "children": [],
                                        "property": {},
                                        "raw_name": "action_id",
                                        "aggregate": None,
                                        "field_type": "string",
                                        "display_name": "操作ID(action_id)",
                                        "selectedValue": "操作ID(action_id)",
                                        "spec_field_type": "string",
                                    },
                                    "operator": "eq",
                                    "filter": "list_risk_v2",
                                }
                            }
                        ],
                    },
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
                {
                    "rule_name": "default",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
            ],
        }
        result = self.mixin._check_dispatch_rules(attrs)
        self.assertEqual(result, attrs)
        self.assertFalse(result["dispatch_rules"][0]["is_default"])
        self.assertTrue(result["dispatch_rules"][1]["is_default"])

    def test_dispatch_condition_field_not_in_vocabulary_rejected(self):
        """分派条件字段不在词表内（非 select 字段且非直连字段）时拒绝"""
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "configs": {
                "select": [
                    {
                        "table": "47_bklog_bkaudit_plugin_20250926_2ac1656e73",
                        "raw_name": "action_id",
                        "display_name": "操作ID(action_id)",
                        "field_type": "string",
                    }
                ]
            },
            "dispatch_rules": [
                {
                    "rule_name": "r1",
                    "conditions": {"condition": make_dispatch_condition("not_exist_field")},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
                {
                    "rule_name": "default",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_dispatch_rules(attrs)
        self.assertIn("不在可选范围内", str(cm.exception))

    def test_dispatch_condition_passthrough_field_rejected(self):
        """直连字段（risk_level 等）不在 select 词表内，应被拒绝"""
        attrs = {
            "binding_type": BindingType.PLATFORM_BINDING,
            "configs": {
                "select": [
                    {
                        "table": "47_bklog_bkaudit_plugin_20250926_2ac1656e73",
                        "raw_name": "action_id",
                        "display_name": "操作ID(action_id)",
                        "field_type": "string",
                    }
                ]
            },
            "dispatch_rules": [
                {
                    "rule_name": "r1",
                    "conditions": {"condition": make_dispatch_condition("risk_level", filters=["HIGH"])},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
                {
                    "rule_name": "default",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
            ],
        }
        with self.assertRaises(serializers.ValidationError) as cm:
            self.mixin._check_dispatch_rules(attrs)
        self.assertIn("不在可选范围内", str(cm.exception))


class PlatformVsSceneBindingTest(TestCase):
    """全局策略与场景策略区分逻辑测试"""

    def setUp(self):
        super().setUp()
        self.control = Control.objects.create(
            control_id="control-bkm",
            control_name="BKM Control",
            control_type_id=ControlTypeChoices.BKM.value,
        )
        ControlVersion.objects.create(control_id=self.control.control_id, control_version=1)
        self.scene = Scene.objects.create(name="test_binding_scene", description="test")
        from apps.notice.models import NoticeGroup

        self.notice_group = NoticeGroup.objects.create(
            group_name="test_binding_group",
            group_member=["admin"],
            notice_config=[{"msg_type": "mail"}],
        )
        BindingMetadataHelper.create_resource_binding(
            resource_id=str(self.notice_group.group_id),
            resource_type=ResourceVisibilityType.NOTICE_GROUP,
            scene_id=self.scene.scene_id,
        )

    def _build_platform_strategy_payload(self):
        """构建全局策略 payload"""
        return {
            "namespace": self.namespace,
            "strategy_name": "platform_strategy",
            "binding_type": BindingType.PLATFORM_BINDING,
            "control_id": self.control.control_id,
            "control_version": 1,
            "strategy_type": StrategyType.MODEL.value,
            "configs": {
                "agg_condition": [],
                "agg_dimension": [],
                "agg_interval": 60,
                "algorithms": [{"method": "gt", "threshold": 1}],
                "detects": {"count": 1, "alert_window": 1},
            },
            "tags": [],
            "notice_groups": [],
            "description": "",
            "risk_level": RiskLevel.HIGH.value,
            "risk_hazard": "",
            "risk_guidance": "",
            "risk_title": "risk",
            "processor_groups": [self.notice_group.group_id],
            "event_basic_field_configs": [],
            "event_data_field_configs": [],
            "event_evidence_field_configs": [],
            "risk_meta_field_config": [],
            "dispatch_rules": [
                {
                    "rule_name": "default",
                    "conditions": {},
                    "target_scene_id": self.scene.scene_id,
                    "processor": [self.notice_group.group_id],
                    "follower": [self.notice_group.group_id],
                    "confirmer": [self.notice_group.group_id],
                },
            ],
        }

    def _build_scene_strategy_payload(self):
        """构建场景策略 payload"""
        return {
            "namespace": self.namespace,
            "strategy_name": "scene_strategy",
            "scene_id": self.scene.scene_id,
            "binding_type": BindingType.SCENE_BINDING,
            "control_id": self.control.control_id,
            "control_version": 1,
            "strategy_type": StrategyType.MODEL.value,
            "configs": {
                "agg_condition": [],
                "agg_dimension": [],
                "agg_interval": 60,
                "algorithms": [{"method": "gt", "threshold": 1}],
                "detects": {"count": 1, "alert_window": 1},
            },
            "tags": [],
            "notice_groups": [],
            "description": "",
            "risk_level": RiskLevel.HIGH.value,
            "risk_hazard": "",
            "risk_guidance": "",
            "risk_title": "risk",
            "processor_groups": [self.notice_group.group_id],
            "event_basic_field_configs": [],
            "event_data_field_configs": [],
            "event_evidence_field_configs": [],
            "risk_meta_field_config": [],
        }

    def test_platform_binding_requires_dispatch_rules(self):
        """全局策略必须有分派规则"""
        payload = self._build_platform_strategy_payload()
        payload["dispatch_rules"] = []
        serializer = CreateStrategyRequestSerializer(data=payload)
        self.assertFalse(serializer.is_valid())
        self.assertIn("分派规则", str(serializer.errors))

    def test_platform_binding_rejects_scene_id(self):
        """全局策略不允许携带 scene_id"""
        payload = self._build_platform_strategy_payload()
        payload["scene_id"] = self.scene.scene_id
        serializer = CreateStrategyRequestSerializer(data=payload)
        self.assertFalse(serializer.is_valid())
        self.assertIn("scene_id", str(serializer.errors))

    def test_scene_binding_requires_scene_id(self):
        """场景策略必须携带 scene_id"""
        payload = self._build_scene_strategy_payload()
        payload.pop("scene_id")
        serializer = CreateStrategyRequestSerializer(data=payload)
        self.assertFalse(serializer.is_valid())
        self.assertIn("scene_id", str(serializer.errors))

    def test_scene_binding_rejects_dispatch_rules(self):
        """场景策略不允许配置分派规则"""
        payload = self._build_scene_strategy_payload()
        payload["dispatch_rules"] = [
            {
                "rule_name": "default",
                "conditions": {},
                "target_scene_id": self.scene.scene_id,
                "processor": [self.notice_group.group_id],
                "follower": [self.notice_group.group_id],
                "confirmer": [self.notice_group.group_id],
            }
        ]
        serializer = CreateStrategyRequestSerializer(data=payload)
        self.assertFalse(serializer.is_valid())
        self.assertIn("分派规则", str(serializer.errors))

    def test_valid_platform_binding(self):
        """有效的全局策略配置"""
        payload = self._build_platform_strategy_payload()
        serializer = CreateStrategyRequestSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["binding_type"], BindingType.PLATFORM_BINDING)

    def test_valid_scene_binding(self):
        """有效的场景策略配置"""
        payload = self._build_scene_strategy_payload()
        serializer = CreateStrategyRequestSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["binding_type"], BindingType.SCENE_BINDING)
        self.assertEqual(serializer.validated_data["scene_id"], self.scene.scene_id)


class ReservedFieldMappingValidationTest(TestCase):
    """保留字段（event_data/strategy_id/strategy_rule_id）映射校验测试

    背景：SQL 构造对外层输出固定生成这三个字段（普通策略=UDF/策略ID/命中规则，系统策略=直传），
    mapping 中的同名配置会产生重复列或覆盖命中结果（错绑规则），校验层需直接拒绝。
    """

    def setUp(self):
        super().setUp()
        self.serializer = CreateStrategyRequestSerializer()

    @staticmethod
    def _build_attrs(source, extra_fields):
        # 必配映射字段（raw_event_id/event_source/operator）先行满足，再叠加被测字段
        base_fields = [
            {"field_name": "raw_event_id", "map_config": {"source_field": "事件ID"}},
            {"field_name": "event_source", "map_config": {"source_field": "IP"}},
            {"field_name": "operator", "map_config": {"source_field": "操作人用户名"}},
        ]
        return {
            "strategy_type": StrategyType.RULE.value,
            "source": source,
            "event_basic_field_configs": base_fields + extra_fields,
        }

    def test_regular_strategy_rejects_reserved_mapping(self):
        """普通策略：保留字段配置映射直接拒绝（防止错绑规则）"""
        from rest_framework import serializers as drf_serializers

        for reserved in ("strategy_rule_id", "strategy_id", "event_data"):
            attrs = self._build_attrs("user", [{"field_name": reserved, "map_config": {"target_value": "999"}}])
            with self.assertRaises(drf_serializers.ValidationError) as cm:
                self.serializer._validate_event_basic_field_configs(attrs)
            self.assertIn("系统保留字段", str(cm.exception))

    def test_system_strategy_allows_source_field_mapping(self):
        """系统策略：保留字段来源字段直传合法"""
        attrs = self._build_attrs(
            "system", [{"field_name": "strategy_rule_id", "map_config": {"source_field": "发现规则ID"}}]
        )
        self.assertEqual(self.serializer._validate_event_basic_field_configs(attrs), attrs)

    def test_system_strategy_rejects_target_value_mapping(self):
        """系统策略：保留字段固定值映射拒绝（会覆盖直传结果）"""
        from rest_framework import serializers as drf_serializers

        attrs = self._build_attrs("system", [{"field_name": "strategy_rule_id", "map_config": {"target_value": "999"}}])
        with self.assertRaises(drf_serializers.ValidationError) as cm:
            self.serializer._validate_event_basic_field_configs(attrs)
        self.assertIn("不支持固定值", str(cm.exception))

    def test_regular_strategy_without_reserved_mapping_passes(self):
        """普通策略：不含保留字段映射时正常通过"""
        attrs = self._build_attrs("user", [{"field_name": "event_content", "map_config": {"source_field": "操作ID"}}])
        self.assertEqual(self.serializer._validate_event_basic_field_configs(attrs), attrs)


class PlatformBindingScenePermissionTest(TestCase):
    """全局策略使用独立的数据权限口径。"""

    def setUp(self):
        super().setUp()
        from services.web.strategy_v2.serializers import UpdateStrategyRequestSerializer

        self.serializer = UpdateStrategyRequestSerializer()
        self.plugin = CollectorPlugin.objects.create(**PLUGIN_DATA)
        GlobalMetaConfig.set(
            COLLECTOR_PLUGIN_ID,
            self.plugin.collector_plugin_id,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=self.namespace,
        )

    def _build_attrs(self, binding_type, scene_id=None):
        attrs = {
            "namespace": self.namespace,
            "binding_type": binding_type,
            "strategy_type": StrategyType.RULE.value,
            "configs": {
                "config_type": "EventLog",
                "data_source": {
                    "system_ids": ["bk_audit_unauthorized"],
                    "source_type": "stream_source",
                    "rt_id": self.plugin.result_table_id,
                },
            },
            "notice_groups": [],
            "processor_groups": [],
            "strategy_id": 123456,
        }
        if scene_id is not None:
            attrs["scene_id"] = scene_id
        return attrs

    def test_platform_log_does_not_require_operator_search_permission(self):
        attrs = self._build_attrs(BindingType.PLATFORM_BINDING)
        with patch(
            "services.web.strategy_v2.serializers.ScopePermission.get_system_ids", return_value=[]
        ) as user_systems:
            self.serializer._validate_strategy_data_permission(attrs)
        user_systems.assert_not_called()
        self.assertTrue(attrs["_uses_collector_log"])

    def test_platform_link_table_uses_its_namespace_collector(self):
        log_id = self.plugin.result_table_id
        link_config = {
            "links": [
                {
                    "left_table": {"rt_id": "synthetic_asset", "table_type": "BizRt"},
                    "right_table": {"rt_id": log_id, "table_type": "EventLog", "system_ids": ["system-a"]},
                }
            ]
        }
        link = LinkTable.objects.create(
            namespace=self.namespace, uid=uuid4(), version=1, name="logs", config=link_config
        )
        attrs = self._build_attrs(BindingType.PLATFORM_BINDING)
        attrs["configs"] = {"config_type": "LinkTable", "data_source": {"link_table": {"uid": link.uid, "version": 1}}}
        attrs["sql"] = f"WITH logs AS (SELECT event_id FROM {log_id}) SELECT event_id FROM logs"
        with patch.object(self.serializer, "_validate_platform_project_tables") as check_sources:
            self.serializer._validate_strategy_data_permission(attrs)
            check_sources.assert_called_once_with({"synthetic_asset"})

            link_config["links"][0]["right_table"]["rt_id"] = "old_collector_table"
            link.config = link_config
            link.save(update_fields=["config"])
            with self.assertRaises(serializers.ValidationError) as error:
                self.serializer._validate_strategy_data_permission(attrs)
            self.assertIn("rt_id", error.exception.detail)

    def test_platform_binding_checks_project_table_permission_without_personal_query(self):
        from services.web.bkbase.constants import BKBaseVersion

        attrs = self._build_attrs(BindingType.PLATFORM_BINDING)
        attrs["configs"]["config_type"] = "BizRt"
        rt_id = attrs["configs"]["data_source"]["rt_id"]
        prefix = "services.web.strategy_v2.serializers"
        with (
            patch(f"{prefix}.get_bkbase_version", return_value=BKBaseVersion.V3),
            patch(f"{prefix}.bkbase_permissions.user_auth_check", return_value=False) as user_permission,
            patch(f"{prefix}.bkbase_permissions.project_data_batch_check") as project_permission,
            patch(f"{prefix}.bkbase_permissions.project_data_batch_add") as project_grant,
        ):
            project_permission.return_value = {"permissions": [], "no_permissions": [rt_id]}
            with self.assertRaises(serializers.ValidationError):
                self.serializer._validate_strategy_data_permission(attrs)
            project_permission.return_value = {"permissions": [rt_id], "no_permissions": []}
            self.serializer._validate_strategy_data_permission(attrs)
            self.assertEqual(project_permission.call_args.kwargs["object_ids"], [rt_id])
            user_permission.assert_not_called()
            project_grant.assert_not_called()

    def test_scene_binding_still_checks_data_permission(self):
        """场景策略：仍按场景校验数据源系统授权（未被修复破坏）"""
        from unittest import mock

        from rest_framework import serializers as drf_serializers

        attrs = self._build_attrs(BindingType.SCENE_BINDING, scene_id=99)
        with mock.patch.object(self.serializer, "get_scene_id", return_value=99), mock.patch(
            "apps.meta.resources.SystemListAllResource.request",
            return_value=[{"system_id": "bk_audit_authorized"}],
        ):
            with self.assertRaises(drf_serializers.ValidationError) as cm:
                self.serializer._validate_strategy_data_permission(attrs)
        self.assertIn("不在场景", str(cm.exception))
