# -*- coding: utf-8 -*-
from django.test import SimpleTestCase

from services.web.risk.whitelist.constants import WhitelistType
from services.web.risk.whitelist.match import (
    append_risk_match_fields,
    as_where_scope,
    match_scope,
    scope_field_names,
    validate_match_scope,
)


def _field(name, field_type="string"):
    return {"table": "event", "raw_name": name, "display_name": name, "field_type": field_type}


def _leaf(name, value, operator="eq", field_type="string"):
    return {"condition": {"field": _field(name, field_type), "operator": operator, "filter": value}}


def _scope(*nodes, connector="and"):
    return {"connector": connector, "conditions": list(nodes)}


class WhitelistMatchTests(SimpleTestCase):
    def test_and_group_requires_every_condition(self):
        scope = _scope(_leaf("strategy_id", "9"), _leaf("operator", "alice"))
        event = {"strategy_id": 9, "operator": "alice"}
        self.assertTrue(match_scope(scope, event))
        event["operator"] = "bob"
        self.assertFalse(match_scope(scope, event))

    def test_neq_and_or_across_groups(self):
        scope = _scope(
            _scope(_leaf("strategy_id", "1")),
            _scope(_leaf("raw_event_id", "keep", operator="neq")),
            connector="or",
        )
        self.assertTrue(match_scope(scope, {"strategy_id": "2", "raw_event_id": "other"}))
        self.assertFalse(match_scope(scope, {"strategy_id": "2", "raw_event_id": "keep"}))

    def test_false_positive_rejects_strategy_only(self):
        scope = _scope(_leaf("strategy_id", "1"))
        self.assertEqual(
            validate_match_scope(scope, WhitelistType.FALSE_POSITIVE),
            "只有命中策略条件时不允许误报加白",
        )
        self.assertEqual(validate_match_scope(scope, WhitelistType.RISK_ACCEPTANCE), "")

    def test_compare_operator_is_not_limited_to_eq(self):
        # count 是数值字段，比较类运算符可用（口径同审计策略）
        scope = _scope(_leaf("strategy_id", "1"), _leaf("count", "5", operator="gt", field_type="long"))
        self.assertEqual(validate_match_scope(scope, WhitelistType.RISK_ACCEPTANCE), "")
        self.assertTrue(match_scope(scope, {"strategy_id": "1", "count": 8}))
        self.assertFalse(match_scope(scope, {"strategy_id": "1", "count": 3}))

    def test_validate_requires_strategy_eq_with_value(self):
        # 其它条件依赖命中策略取值：策略条件固定等于且不能为空
        neq = _scope(_leaf("strategy_id", "1", operator="neq"), _leaf("operator", "alice"))
        self.assertEqual(validate_match_scope(neq, WhitelistType.RISK_ACCEPTANCE), "命中策略条件的操作符只能为等于")
        empty = _scope(_leaf("strategy_id", ""), _leaf("operator", "alice"))
        self.assertEqual(validate_match_scope(empty, WhitelistType.RISK_ACCEPTANCE), "命中策略条件不能为空")

    def test_validate_operator_not_narrowed_by_field_type(self):
        # 创建口径只校验运算符在白名单内（RuleAuditConditionOperator），不再按字段类型二次收窄：
        # 字符串字段可配比较类运算符，数值字段可配模糊匹配，比较方式由求值按字段类型归一。
        gt_text = _scope(_leaf("strategy_id", "1"), _leaf("operator", "a", operator="gt"))
        self.assertEqual(validate_match_scope(gt_text, WhitelistType.RISK_ACCEPTANCE), "")
        like_number = _scope(
            _leaf("strategy_id", "1"),
            _leaf("count", "5", operator="like", field_type="long"),
        )
        self.assertEqual(validate_match_scope(like_number, WhitelistType.RISK_ACCEPTANCE), "")
        in_text = _scope(_leaf("strategy_id", "1"), _leaf("operator", "a", operator="include"))
        self.assertEqual(validate_match_scope(in_text, WhitelistType.RISK_ACCEPTANCE), "")

    def test_validate_operator_within_rule_audit_scope(self):
        # match_all 不在审计策略条件操作符（RuleAuditConditionOperator）范围内
        scope = _scope(_leaf("strategy_id", "1"), _leaf("operator", "a", operator="match_all"))
        self.assertEqual(validate_match_scope(scope, WhitelistType.RISK_ACCEPTANCE), "条件操作符不支持")

    def test_validate_connector_within_filter_connector(self):
        # 连接符与策略同源（FilterConnector）：非 and / or 直接拒绝，避免落到求值侧兜底成“匹配范围未完善”
        scope = _scope(_leaf("strategy_id", "1"), _leaf("operator", "a"), connector="&&")
        self.assertEqual(validate_match_scope(scope, WhitelistType.RISK_ACCEPTANCE), "匹配范围连接符不支持")
        nested = _scope(_scope(_leaf("strategy_id", "1"), _leaf("operator", "a"), connector="&&"), connector="or")
        self.assertEqual(validate_match_scope(nested, WhitelistType.RISK_ACCEPTANCE), "匹配范围连接符不支持")
        # 缺省连接符按 and 处理（向后兼容），不报错
        self.assertEqual(
            validate_match_scope(
                {"conditions": [_leaf("strategy_id", "1"), _leaf("operator", "a")]}, WhitelistType.RISK_ACCEPTANCE
            ),
            "",
        )

    def test_validate_allows_numeric_compare_on_long_field(self):
        # 长整型字段配 gt 必须放行：数值字段比较是白名单常规用法
        scope = _scope(_leaf("strategy_id", "1"), _leaf("count", "5", operator="gt", field_type="long"))
        self.assertEqual(validate_match_scope(scope, WhitelistType.RISK_ACCEPTANCE), "")

    def test_single_risk_appends_strategy_and_event(self):
        scope = append_risk_match_fields(_scope(_leaf("operator", "alice")), strategy_id=9, raw_event_id="evt-1")
        event = {"strategy_id": 9, "raw_event_id": "evt-1", "operator": "alice"}
        self.assertTrue(match_scope(scope, event))
        event["raw_event_id"] = "evt-2"
        self.assertFalse(match_scope(scope, event))
        self.assertNotIn("risk_id", _operators(scope))

    def test_appended_risk_fields_use_eq(self):
        scope = append_risk_match_fields({}, strategy_id=9, raw_event_id="evt-1")
        operators = _operators(scope)
        self.assertEqual(operators["strategy_id"], "eq")
        self.assertEqual(operators["raw_event_id"], "eq")
        self.assertNotIn("risk_id", operators)

    def test_existing_operator_is_kept(self):
        scope = append_risk_match_fields(
            _scope(_leaf("strategy_id", "9", operator="neq")),
            strategy_id=9,
            raw_event_id="evt-1",
        )
        operators = _operators(scope)
        self.assertEqual(operators["strategy_id"], "neq")
        self.assertEqual(operators["raw_event_id"], "eq")
        self.assertEqual(_field_count(scope, "strategy_id"), 1)

    def test_frontend_leaf_uses_real_field_type(self):
        # 前端 groups 叶子不带 field_type 时按标准事件字段兜底：策略 ID 是 long，
        # 否则求值按字符串比较，数值条件会按字典序误判（"100" < "20"）。
        def groups(field_type=None):
            leaf = {"field": "strategy_id", "field_name": "命中策略ID", "operator": "gt", "value": "20"}
            if field_type:
                leaf["field_type"] = field_type
            return {"connector": "and", "groups": [{"connector": "and", "conditions": [leaf]}]}

        self.assertEqual(_types(as_where_scope(groups()))["strategy_id"], "long")
        # 前端已带类型时以前端为准
        self.assertEqual(_types(as_where_scope(groups(field_type="string")))["strategy_id"], "string")
        # 数值比较走数值归一：100 > 20 成立，字典序会误判为不成立
        self.assertTrue(match_scope(groups(), {"strategy_id": 100}))
        self.assertFalse(match_scope(groups(), {"strategy_id": 5}))

    def test_appended_condition_uses_real_field_type(self):
        scope = append_risk_match_fields({}, strategy_id=9, raw_event_id="evt-1")
        types = _types(scope)
        self.assertEqual(types["strategy_id"], "long")
        self.assertEqual(types["raw_event_id"], "string")
        self.assertEqual(validate_match_scope(scope, WhitelistType.RISK_ACCEPTANCE), "")

    def test_frontend_groups_are_a_complete_scope(self):
        scope = {
            "groups": [
                {
                    "connector": "and",
                    "conditions": [
                        {"field": "strategy_id", "operator": "eq", "value": "312"},
                        {"field": "event_id", "operator": "eq", "value": "11"},
                    ],
                }
            ]
        }
        self.assertEqual(validate_match_scope(scope, WhitelistType.FALSE_POSITIVE), "")
        self.assertTrue(match_scope(scope, {"strategy_id": "312", "event_id": "11"}))
        self.assertFalse(match_scope(scope, {"strategy_id": "312", "event_id": "12"}))

    def test_field_label_still_matches_raw_name(self):
        scope = {
            "connector": "and",
            "groups": [
                {
                    "connector": "and",
                    "conditions": [
                        {
                            "field": "strategy_id",
                            "field_name": "命中策略(ID)",
                            "operator": "eq",
                            "value": "359",
                        }
                    ],
                }
            ],
        }
        event = {"strategy_id": 359, "raw_event_id": "abc", "event_data": {"事件ID": "x"}}
        self.assertTrue(match_scope(scope, event))
        self.assertFalse(match_scope(scope, {**event, "strategy_id": 1}))

    def test_event_data_display_name_matches(self):
        scope = {
            "connector": "and",
            "groups": [
                {
                    "connector": "and",
                    "conditions": [
                        {"field": "strategy_id", "field_name": "命中策略(ID)", "operator": "eq", "value": "359"},
                        {"field": "username", "field_name": "操作人用户名", "operator": "eq", "value": "alice"},
                    ],
                }
            ],
        }
        event = {"strategy_id": 359, "event_data": {"操作人用户名": "alice", "事件ID": "e-1"}}
        self.assertTrue(match_scope(scope, event))
        self.assertFalse(match_scope(scope, {**event, "event_data": {"操作人用户名": "bob"}}))

    def test_blank_event_id_is_not_appended(self):
        scope = append_risk_match_fields({}, strategy_id=9, raw_event_id="")
        self.assertNotIn("raw_event_id", _operators(scope))

    def test_mixed_connector_within_group_rejected(self):
        # 组内同时出现 and 与 or 两种连接符（首位无上一条被忽略），无法用两层条件树表达
        # （求值只认组 connector），创建入口前置拒绝。
        scope = {
            "connector": "and",
            "groups": [
                {
                    "connector": "or",
                    "conditions": [
                        {"field": "strategy_id", "operator": "eq", "value": "9", "connector": "or"},
                        {"field": "operator", "operator": "eq", "value": "alice", "connector": "and"},
                        {"field": "operator", "operator": "eq", "value": "bob", "connector": "or"},
                    ],
                }
            ],
        }
        self.assertEqual(
            validate_match_scope(scope, WhitelistType.RISK_ACCEPTANCE),
            "匹配范围同一分组内不支持混合使用“且 / 或”连接符",
        )

    def test_or_group_with_default_and_leaf_accepted(self):
        # 前端只有组级连接符开关，叶子 connector 多为默认 'and'。
        # 组选 'or' 表达 A OR B 时，首叶默认 connector 不应被当成“混用”拒绝（用户复现样例）。
        scope = {
            "connector": "and",
            "groups": [
                {
                    "connector": "or",
                    "conditions": [
                        {"field": "strategy_id", "operator": "eq", "value": "313", "connector": "and"},
                        {"field": "raw_event_id", "operator": "eq", "value": "山地车", "connector": "or"},
                    ],
                }
            ],
        }
        self.assertEqual(validate_match_scope(scope, WhitelistType.FALSE_POSITIVE), "")
        # 组 connector 为 or：命中任一条件即可
        self.assertTrue(match_scope(scope, {"strategy_id": "313", "raw_event_id": "其它"}))
        self.assertTrue(match_scope(scope, {"strategy_id": "其它", "raw_event_id": "山地车"}))
        # 两条都不命中
        self.assertFalse(match_scope(scope, {"strategy_id": "其它", "raw_event_id": "其它"}))

    def test_uniform_connector_group_flat_match(self):
        # 组内统一连接符：正常按组 connector 求值（正反例）
        scope = {
            "connector": "and",
            "groups": [
                {
                    "connector": "and",
                    "conditions": [
                        {"field": "strategy_id", "operator": "eq", "value": "9"},
                        {"field": "operator", "operator": "eq", "value": "alice"},
                    ],
                }
            ],
        }
        self.assertEqual(validate_match_scope(scope, WhitelistType.FALSE_POSITIVE), "")
        self.assertTrue(match_scope(scope, {"strategy_id": "9", "operator": "alice"}))
        self.assertFalse(match_scope(scope, {"strategy_id": "9", "operator": "bob"}))
        self.assertFalse(match_scope(scope, {"strategy_id": "1", "operator": "alice"}))

    def test_top_or_each_branch_requires_strategy(self):
        # 顶层 OR：策略只出现在第一组时，第二组（无策略）会脱离策略约束单独命中其它策略数据 -> 拒绝
        scope = {
            "connector": "or",
            "groups": [
                {"connector": "and", "conditions": [{"field": "strategy_id", "operator": "eq", "value": "9"}]},
                {"connector": "and", "conditions": [{"field": "operator", "operator": "eq", "value": "alice"}]},
            ],
        }
        self.assertEqual(
            validate_match_scope(scope, WhitelistType.RISK_ACCEPTANCE),
            "匹配范围必须包含命中策略",
        )
        # 反例：两个分支都含策略则放行
        ok = {
            "connector": "or",
            "groups": [
                {
                    "connector": "and",
                    "conditions": [
                        {"field": "strategy_id", "operator": "eq", "value": "9"},
                        {"field": "operator", "operator": "eq", "value": "alice"},
                    ],
                },
                {
                    "connector": "and",
                    "conditions": [
                        {"field": "strategy_id", "operator": "eq", "value": "9"},
                        {"field": "operator", "operator": "eq", "value": "bob"},
                    ],
                },
            ],
        }
        self.assertEqual(validate_match_scope(ok, WhitelistType.FALSE_POSITIVE), "")

    def test_append_risk_fields_into_every_or_group(self):
        # 组间 OR：strategy_id 必须注入每个可命中分支，否则未注入分支脱离策略约束
        scope = {
            "connector": "or",
            "groups": [
                {"connector": "and", "conditions": [{"field": "operator", "operator": "eq", "value": "alice"}]},
                {"connector": "and", "conditions": [{"field": "operator", "operator": "eq", "value": "bob"}]},
            ],
        }
        scope = append_risk_match_fields(scope, strategy_id=9)
        # 注入后每个分支带 strategy_id，转成条件树后各分支都必须含策略约束
        tree_scope = as_where_scope(scope)
        self.assertGreaterEqual(_field_count(tree_scope, "strategy_id"), 2)
        self.assertIn("strategy_id", scope_field_names(scope))
        # 正确策略下两个分支都可命中
        self.assertTrue(match_scope(scope, {"strategy_id": "9", "operator": "bob"}))
        # 策略不匹配时，未注入的 OR 分支不得单独命中
        self.assertFalse(match_scope(scope, {"strategy_id": "1", "operator": "bob"}))


def _operators(scope):
    found = {}

    def walk(node):
        condition = node.get("condition")
        if condition:
            found[condition["field"]["raw_name"]] = condition["operator"]
        for child in node.get("conditions") or []:
            walk(child)

    walk(scope)
    return found


def _types(scope):
    """条件树 / groups 快照里的 字段名 -> field_type。"""

    found = {}

    def walk(node):
        condition = node.get("condition")
        if condition:
            found[condition["field"]["raw_name"]] = condition["field"].get("field_type")
        for child in node.get("conditions") or []:
            walk(child)

    walk(scope)
    return found


def _field_count(scope, raw_name):
    count = 0

    def walk(node):
        nonlocal count
        condition = node.get("condition")
        if condition and condition["field"]["raw_name"] == raw_name:
            count += 1
        for child in node.get("conditions") or []:
            walk(child)

    walk(scope)
    return count
