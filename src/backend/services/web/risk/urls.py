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

from bk_resource.routers import ResourceRouter
from blueapps.account.decorators import login_exempt
from django.conf.urls import include
from django.urls import path

from services.web.risk import mcp_views, views

router = ResourceRouter()
router.register_module(views)
router.register("mcp_user/risks", mcp_views.MCPRiskAnalysisViewSet)
router.register("mcp_user/risk", mcp_views.MCPUserRiskViewSet)
router.register("mcp_user/event", mcp_views.MCPUserEventViewSet)
router.register("mcp_user/analyse_report", mcp_views.MCPUserAnalyseReportViewSet)

urlpatterns = (
    path("", include(router.urls)),
    path("risk/sops_task_callback/<str:token>/", login_exempt(views.SopsTaskCallbackView.as_view())),
)
