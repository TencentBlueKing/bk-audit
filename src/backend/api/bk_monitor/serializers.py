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

from django.utils.translation import gettext_lazy
from rest_framework import serializers

# 单批上报 HTTP 预算的接口边界；tasks.py 下发前复用同一范围，避免配置派生值越界。
REPORT_REQUEST_TIMEOUT_MIN = 0.001
REPORT_REQUEST_TIMEOUT_MAX = 300


class MetricDataSerializer(serializers.Serializer):
    target = serializers.CharField(label=gettext_lazy("来源标识如IP"))
    metrics = serializers.DictField(label=gettext_lazy("自定义指标"))
    dimension = serializers.DictField(label=gettext_lazy("自定义维度"), default=dict)
    timestamp = serializers.IntegerField(label=gettext_lazy("数据时间(ms)"), default=0)

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        if not data["timestamp"]:
            data["timestamp"] = int(datetime.datetime.now().timestamp() * 1000)
        return data


class ReportMetricSerializer(serializers.Serializer):
    data_id = serializers.IntegerField(label=gettext_lazy("数据通道标识"), min_value=0)
    access_token = serializers.CharField(label=gettext_lazy("数据通道标识验证码"))
    data = MetricDataSerializer(label=gettext_lazy("指标数据"), many=True)
    # 内部参数：单批上报的 HTTP 预算，不发给监控平台。
    request_timeout = serializers.FloatField(
        required=False,
        min_value=REPORT_REQUEST_TIMEOUT_MIN,
        max_value=REPORT_REQUEST_TIMEOUT_MAX,
        write_only=True,
    )


# 事件数据序列化器
class EventDataSerializer(MetricDataSerializer):
    event_name = serializers.CharField(label=gettext_lazy("事件名称"))
    event = serializers.DictField(label=gettext_lazy("事件内容"))
    metrics = None


class ReportEventSerializer(ReportMetricSerializer):
    data = EventDataSerializer(label=gettext_lazy("事件数据"), many=True)
