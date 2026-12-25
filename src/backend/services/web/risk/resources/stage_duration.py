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
from collections import defaultdict

from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy
from rest_framework import serializers

from apps.permission.handlers.actions import ActionEnum
from services.web.risk.models import Risk, RiskAuditInstance, TicketNode, UserType
from services.web.risk.resources.risk import RiskMeta
from services.web.risk.serializers import (
    RiskStageDurationRequestSerializer,
    RiskStageTimelineSerializer,
)
from services.web.risk.stage_duration import build_timeline
from services.web.risk.stage_query import iter_stage_timelines, select_stages
from services.web.risk.stage_statistics import StrategyStatistics


class DurationStatisticsSerializer(serializers.Serializer):
    applicable_count = serializers.IntegerField(min_value=0)
    valid_count = serializers.IntegerField(min_value=0)
    missing_count = serializers.IntegerField(min_value=0)
    missing_reasons = serializers.DictField(child=serializers.IntegerField(min_value=1))
    coverage = serializers.FloatField(min_value=0, max_value=1, allow_null=True)
    p50 = serializers.FloatField(min_value=0, allow_null=True)
    p90 = serializers.FloatField(min_value=0, allow_null=True)
    p95 = serializers.FloatField(min_value=0, allow_null=True)


class FunnelStageSerializer(serializers.Serializer):
    stage = serializers.CharField()
    risk_count = serializers.IntegerField(min_value=1)
    arrival_rate = serializers.FloatField(min_value=0, max_value=1)
    stage_count = serializers.IntegerField(min_value=1)
    completed_count = serializers.IntegerField(min_value=0)
    results = serializers.DictField(child=serializers.IntegerField(min_value=1))
    transitions = serializers.DictField(child=serializers.IntegerField(min_value=1))
    external_duration_seconds = DurationStatisticsSerializer(required=False)
    sync_delay_seconds = DurationStatisticsSerializer(required=False)
    entry_to_start_seconds = DurationStatisticsSerializer(required=False)
    completion_to_exit_seconds = DurationStatisticsSerializer(required=False)
    in_progress_count = serializers.IntegerField(min_value=0)
    duration_seconds = DurationStatisticsSerializer()


class StrategyFunnelSerializer(serializers.Serializer):
    strategy_id = serializers.IntegerField()
    created_count = serializers.IntegerField(min_value=0)
    missing_creation_count = serializers.IntegerField(min_value=0)
    total_seconds = DurationStatisticsSerializer()
    close_gap_seconds = DurationStatisticsSerializer()
    creation_delay_seconds = DurationStatisticsSerializer()
    stages = FunnelStageSerializer(many=True)


class RiskStageFunnelResponseSerializer(serializers.Serializer):
    as_of = serializers.DateTimeField(default_timezone=datetime.timezone.utc)
    strategies = StrategyFunnelSerializer(many=True)


class RiskStageDurationResponseSerializer(serializers.Serializer):
    """保留单据时间线和策略汇总各自的响应结构。"""

    def to_internal_value(self, data):
        serializer = RiskStageFunnelResponseSerializer if "strategies" in data else RiskStageTimelineSerializer
        return serializer().run_validation(data)


class GetRiskStageDuration(RiskMeta):
    """指定 risk_id 查询单据时间线，否则按策略汇总可见单据。"""

    name = gettext_lazy("获取风险阶段耗时")
    audit_action = ActionEnum.LIST_RISK
    RequestSerializer = RiskStageDurationRequestSerializer
    ResponseSerializer = RiskStageDurationResponseSerializer

    def perform_request(self, validated_request_data):
        params = validated_request_data
        visible = Risk.load_authed_risks(action=self.audit_action, local_user_types=list(UserType))
        if "strategy_id" in params:
            visible = visible.filter(strategy_id=params["strategy_id"])
        if "risk_id" in params:
            risk = get_object_or_404(visible, risk_id=params["risk_id"])
            self.add_audit_instance_to_context(instance=RiskAuditInstance(risk))
            as_of = params["as_of"]
            nodes = TicketNode.objects.filter(
                risk_id=risk.pk, is_test=params["is_test"], timestamp__lte=as_of.timestamp()
            ).prefetch_related("status_transitions")
            timeline = build_timeline(risk, nodes, as_of)
            timeline["stages"] = select_stages(timeline["stages"], params)
            return timeline

        strategies = defaultdict(StrategyStatistics)
        for timeline in iter_stage_timelines(visible, params):
            strategies[timeline["strategy_id"]].add(timeline)
        return {
            "as_of": params["as_of"],
            "strategies": [stats.summarize(strategy_id) for strategy_id, stats in sorted(strategies.items())],
        }
