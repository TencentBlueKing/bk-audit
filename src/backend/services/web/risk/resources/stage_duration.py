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

from django.shortcuts import get_object_or_404
from django.utils.translation import gettext_lazy

from apps.permission.handlers.actions import ActionEnum
from services.web.risk.models import Risk, RiskAuditInstance, TicketNode, UserType
from services.web.risk.resources.risk import RiskMeta
from services.web.risk.serializers import (
    RiskStageDurationRequestSerializer,
    RiskStageDurationResponseSerializer,
)
from services.web.risk.stage_duration import build_timeline


class GetRiskStageDuration(RiskMeta):
    name = gettext_lazy("获取风险阶段耗时")
    audit_action = ActionEnum.LIST_RISK
    RequestSerializer = RiskStageDurationRequestSerializer
    ResponseSerializer = RiskStageDurationResponseSerializer

    def perform_request(self, validated_request_data):
        visible = Risk.load_authed_risks(action=self.audit_action, local_user_types=list(UserType))
        risk = get_object_or_404(visible, risk_id=validated_request_data["risk_id"])
        self.add_audit_instance_to_context(instance=RiskAuditInstance(risk))
        as_of = validated_request_data["as_of"]
        nodes = TicketNode.objects.filter(
            risk_id=risk.risk_id, is_test=validated_request_data["is_test"], timestamp__lte=as_of.timestamp()
        )
        timeline = build_timeline(risk, nodes.prefetch_related("status_transitions"), as_of)
        if "pa_id" in validated_request_data:
            timeline["stages"] = [
                stage
                for stage in timeline["stages"]
                if stage["external"] and stage["external"]["pa_id"] == validated_request_data["pa_id"]
            ]
        return timeline
