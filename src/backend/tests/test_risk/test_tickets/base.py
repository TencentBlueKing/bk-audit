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

from unittest.mock import patch
from uuid import uuid4

from bk_resource import resource
from django.test import TestCase

from apps.meta.models import GlobalMetaConfig
from services.web.risk.constants import SECURITY_PERSON_KEY
from services.web.risk.models import ProcessApplication, Risk, RiskRule
from services.web.risk.tasks import report_risk_stage_timings
from services.web.scene.models import Scene
from tests.test_risk.test_tickets.constants import PA_INFO, RISK_INFO, RULE_INFO


def reported_stages():
    """读取单个策略的蓝鲸上报，按阶段和同步方式索引。"""
    with patch("core.monitor.api.bk_monitor.report_metric", return_value={"results": [True]}) as send:
        report_risk_stage_timings()
    send.assert_called_once()
    return {
        (row["dimension"]["stage"], row["dimension"]["sync_method"]): row["metrics"]
        for row in send.call_args.args[0]["data"]
    }


class TicketTest(TestCase):
    """为风险工单用例提供 Django 事务隔离，避免测试数据在用例间相互污染。"""

    @classmethod
    def setUpTestData(cls):
        """提供工单兜底负责人配置，随测试事务回滚，不依赖本地业务配置。"""
        super().setUpTestData()
        GlobalMetaConfig.set(config_key=SECURITY_PERSON_KEY, config_value=["ticket-test-security"])


class RiskContext:
    def __init__(self, risk_info: dict = None):
        Risk.objects.all().delete()
        risk_info = risk_info or {}
        # 确保策略存在
        strategy_id = risk_info.get("strategy_id", RISK_INFO.get("strategy_id"))
        if strategy_id:
            from services.web.strategy_v2.models import Strategy

            Strategy.objects.get_or_create(
                strategy_id=strategy_id,
                defaults={"strategy_name": f"test_strategy_{strategy_id}"},
            )
        self.risk = Risk.objects.create(**{**RISK_INFO, **risk_info})

    def __enter__(self) -> Risk:
        return self.risk

    def __exit__(self, exc_type, exc_value, traceback):
        self.risk.delete()


class RuleContext:
    def __init__(self, pa_info: dict = None, rule_info: dict = None):
        ProcessApplication.objects.all().delete()
        RiskRule.objects.all().delete()
        # 创建独立场景用于 ResourceBinding，避免测试间场景名冲突
        self.scene = Scene.objects.create(name=f"test_risk_scene_{uuid4().hex}", description="test")
        pa_info = pa_info or {}
        self.pa = resource.risk.create_process_application.perform_request(
            {**PA_INFO, "scene_id": self.scene.scene_id, **pa_info}
        )
        rule_info = rule_info or {}
        self.rule = resource.risk.create_risk_rule.perform_request(
            {**RULE_INFO, "scene_id": self.scene.scene_id, **rule_info, "pa_id": self.pa.id}
        )
        self.rule.is_enabled = True
        self.rule.save()

    def __enter__(self) -> (ProcessApplication, RiskRule):
        return self.pa, self.rule

    def __exit__(self, exc_type, exc_value, traceback):
        self.pa.delete()
        self.rule.delete()
        self.scene.delete()
