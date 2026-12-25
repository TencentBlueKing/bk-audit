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

from collections import defaultdict
from itertools import islice

from django.db.models import Exists, OuterRef, Q, Subquery

from services.web.risk.handlers.ticket import NewRisk
from services.web.risk.models import TicketNode
from services.web.risk.stage_duration import build_timeline


def iter_stage_timelines(visible, params):
    """按首次建单时间限定批次，读取截止时刻前的完整流转历史。"""
    as_of = params["as_of"]
    nodes = TicketNode.objects.filter(is_test=params["is_test"])
    risk_nodes = nodes.filter(risk_id=OuterRef("pk"))
    first_creation = risk_nodes.filter(action=NewRisk.__name__).order_by("timestamp")
    cohort = Q(creation_time__lte=as_of.timestamp())
    if "created_from" in params:
        cohort &= Q(creation_time__gte=params["created_from"].timestamp())
    if "created_to" in params:
        cohort &= Q(creation_time__lt=params["created_to"].timestamp())
    visible = visible.alias(creation_time=Subquery(first_creation.values("timestamp")[:1]))
    visible = visible.filter(cohort | Q(creation_time__isnull=True))
    if params["is_test"]:
        visible = visible.filter(Exists(risk_nodes.filter(timestamp__lte=as_of.timestamp())))
    nodes = nodes.filter(timestamp__lte=as_of.timestamp())
    for timeline in iter_timelines(visible, nodes, as_of):
        timeline["all_stages"] = timeline["stages"]
        timeline["stages"] = select_stages(timeline["all_stages"], params)
        yield timeline


def iter_timelines(risks, nodes, as_of):
    risks = risks.only("risk_id", "strategy", "event_time")
    iterator = risks.iterator(chunk_size=500)
    while batch := list(islice(iterator, 500)):
        history = defaultdict(list)
        for node in nodes.filter(risk_id__in=[risk.pk for risk in batch]).prefetch_related("status_transitions"):
            history[node.risk_id].append(node)
        for risk in batch:
            yield build_timeline(risk, history[risk.pk], as_of)


def select_stages(stages, params):
    return [stage for stage in stages if _matches(stage, params)]


def _matches(stage, params):
    external = stage["external"] or {}
    if "stage" in params and params["stage"] != stage["stage"]:
        return False
    return all(params[field] == external.get(field) for field in ("result", "pa_id", "sync_source") if field in params)
