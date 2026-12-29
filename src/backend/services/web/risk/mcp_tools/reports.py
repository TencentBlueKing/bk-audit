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

from django.core.cache import cache
from django.db.models.functions import Length
from pydantic import BaseModel, Field

from services.web.risk.constants import RISK_RENDER_LOCK_KEY
from services.web.risk.mcp_tools.base import RiskBatchRequest, RiskBatchResponse
from services.web.risk.models import Risk, RiskReport


class GetRiskReportsRequest(RiskBatchRequest):
    offset: int = Field(0, strict=True, ge=0, description="从 0 开始的字符偏移，每份报告独立计算")
    limit: int = Field(12000, strict=True, ge=0, description="每份报告最多返回的字符数，0 表示读取至结尾")


class ReportSummary(BaseModel):
    has_report: bool = Field(description="是否已有报告记录")
    report_generating: bool = Field(description="报告生成锁是否存在，可与 has_report 同时为真")
    status: str | None = Field(description="报告状态，auto 为自动生成，manual 为人工编辑")
    status_label: str | None = Field(description="报告状态显示名")
    updated_at: str | None = Field(description="报告最近更新时间")
    total_length: int = Field(description="报告全文字符数")


class RiskReportItem(ReportSummary):
    risk_id: str = Field(description="风险唯一标识，可用于查询详情、事件和已有报告")
    content: str = Field(description="按字符范围读取的原文片段，可能在 HTML 标签中间截断")
    returned_length: int = Field(description="本次返回的原文字符数")
    truncated: bool = Field(description="本段之后是否还有正文可继续读取")
    next_offset: int | None = Field(description="下一段的起始字符偏移，读至末尾时为空")


class GetRiskReportsResponse(RiskBatchResponse):
    items: list[RiskReportItem] = Field(description="按风险返回报告状态和正文，无报告的可见风险也保留条目")


def load_reports(risks: list[Risk], *, read_content: bool = False) -> dict:
    """批量读取报告状态和长度，只有报告工具需要正文。"""
    locks = {risk.risk_id: RISK_RENDER_LOCK_KEY.format(risk_id=risk.risk_id) for risk in risks}
    active = cache.get_many(list(locks.values())) if locks else {}
    queryset = RiskReport.objects.all()
    if not read_content:
        queryset = queryset.defer("content").annotate(content_length=Length("content"))
    reports = queryset.in_bulk(list(locks))
    result = {}
    for risk_id, lock in locks.items():
        report = reports.get(risk_id)
        content = report.content if report and read_content else ""
        result[risk_id] = {
            "has_report": report is not None,
            "report_generating": active.get(lock) is not None,
            "status": report.status if report else None,
            "status_label": str(report.get_status_display()) if report else None,
            "updated_at": report.updated_at.isoformat() if report and report.updated_at else None,
            "total_length": getattr(report, "content_length", len(content)),
        }
        if read_content:
            result[risk_id]["content"] = content
    return result


def get_risk_reports(params: GetRiskReportsRequest, risks: list[Risk]) -> dict:
    items = []
    end = params.offset + params.limit if params.limit else None
    for risk_id, report in load_reports(risks, read_content=True).items():
        content = report.pop("content")[params.offset : end]
        next_offset = end if end is not None and end < report["total_length"] else None
        items.append(
            {
                **report,
                "risk_id": risk_id,
                "content": content,
                "returned_length": len(content),
                "truncated": next_offset is not None,
                "next_offset": next_offset,
            }
        )
    return {"items": items}
