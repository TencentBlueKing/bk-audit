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

from rest_framework import serializers


class HomeResponseSerializer(serializers.Serializer):
    APP_CODE = serializers.CharField()
    SITE_URL = serializers.CharField()
    REMOTE_STATIC_URL = serializers.CharField()
    STATIC_URL = serializers.CharField()
    STATIC_VERSION = serializers.CharField()
    LOGIN_URL = serializers.CharField()
    csrf_token = serializers.CharField()


class HealthzResponseSerializer(serializers.Serializer):
    healthy = serializers.BooleanField(default=True)


class AgentPingConfigSerializer(serializers.Serializer):
    code = serializers.CharField()
    enabled = serializers.BooleanField(default=True)
    ping_url = serializers.URLField()


class AgentAuthConfigSerializer(serializers.Serializer):
    agents = AgentPingConfigSerializer(many=True, required=False, default=list)

    def validate_agents(self, agents):
        codes = [agent["code"] for agent in agents]
        if len(codes) != len(set(codes)):
            raise serializers.ValidationError("agent code 不可重复")
        return agents
