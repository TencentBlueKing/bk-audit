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

from typing import Any

from celery.result import AsyncResult

from services.web.risk.models import Risk
from services.web.risk.report.providers import AIProvider, EventProvider, Provider
from services.web.risk.report.renderer import _render_template, render_template
from services.web.risk.report.serializers import ReportRiskVariableSerializer
from services.web.risk.report_config import ReportConfig


def build_render_context(
    risk: Risk,
    report_config: ReportConfig,
    enable_cache: bool = False,
) -> tuple[list[Provider], dict[str, Any]]:
    """构建报告模板渲染所需的 Providers 与普通变量上下文。"""
    risk_data = dict(ReportRiskVariableSerializer(risk).data)

    # 将 AIVariableConfig 转换为 dict 格式（AIProvider 需要）
    ai_variables_config = [
        {
            "name": f"ai.{var.name}" if not var.name.startswith("ai.") else var.name,
            "prompt_template": var.prompt_template,
        }
        for var in report_config.ai_variables
    ]

    providers: list[Provider] = [
        AIProvider(
            context={"risk_id": risk.risk_id},
            ai_variables_config=ai_variables_config,
            enable_cache=enable_cache,
        ),
        # EventProvider 用于处理 count(event.field) 等聚合函数
        EventProvider(risk_id=risk.risk_id),
    ]
    variables: dict[str, Any] = {"risk": risk_data}
    return providers, variables


def render_risk_report_content(
    risk: Risk,
    report_config: ReportConfig,
    *,
    enable_cache: bool = False,
    checkpoint_key: str | None = None,
    checkpoint_version: str | None = None,
) -> str:
    """在当前进程内直接渲染风险报告正文，避免跨队列同步等待造成 Worker 阻塞。"""
    providers, variables = build_render_context(
        risk=risk,
        report_config=report_config,
        enable_cache=enable_cache,
    )
    return _render_template(
        template=report_config.template,
        providers=providers,
        variables=variables,
        checkpoint_key=checkpoint_key,
        checkpoint_version=checkpoint_version,
    )


def submit_render_task(
    risk: Risk,
    report_config: ReportConfig,
    enable_cache: bool = False,
) -> AsyncResult:
    """
    提交异步渲染任务（供交互式预览与手动生成报告使用）

    封装 Provider 构建逻辑，调用 render_template.delay()

    Args:
        risk: 风险对象
        report_config: 报告配置（包含 template 和 ai_variables）
        enable_cache: 是否启用 AI 缓存，默认关闭。用户手动生成/预览报告时显式开启

    Returns:
        Celery AsyncResult 对象
    """
    providers, variables = build_render_context(
        risk=risk,
        report_config=report_config,
        enable_cache=enable_cache,
    )

    # 提交异步任务
    return render_template.delay(
        template=report_config.template,
        providers=providers,
        variables=variables,
    )
