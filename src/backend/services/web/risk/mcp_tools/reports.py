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

import re
from typing import Annotated

from django.core.cache import cache
from django.db.models.functions import Length
from pydantic import BaseModel, Field, StrictBool, model_validator

from services.web.risk.constants import RISK_RENDER_LOCK_KEY
from services.web.risk.mcp_tools.base import RiskBatchRequest, RiskBatchResponse
from services.web.risk.models import Risk, RiskReport


class GetRiskReportsRequest(RiskBatchRequest):
    section_indices: list[Annotated[int, Field(strict=True, ge=0)]] | None = Field(
        None, min_length=1, description="已弃用。仅兼容旧 Markdown 章节序号（从 0 开始），与 offset、limit 互斥"
    )
    offset: int = Field(0, strict=True, ge=0, description="从 0 开始的字符偏移，每份报告独立计算")
    limit: int = Field(12000, strict=True, ge=0, description="每份报告最多返回的字符数，0 表示读取至结尾")
    include_outline: StrictBool = Field(False, description="已弃用。仅兼容旧 Markdown 标题大纲")

    @model_validator(mode="after")
    def validate_selection(self):
        if self.section_indices is not None and self.model_fields_set.intersection({"offset", "limit"}):
            raise ValueError("section_indices 和 offset、limit 不能同时使用")
        return self


class ReportHeading(BaseModel):
    index: int = Field(description="从 0 开始的章节序号")
    level: int = Field(description="标题级别，1 至 6")
    title: str = Field(description="章节标题文本")
    offset: int = Field(description="标题行在原文中的字符偏移")


class ReportSummary(BaseModel):
    has_report: bool = Field(description="是否已有报告记录")
    report_generating: bool = Field(description="报告生成锁是否存在，可与 has_report 同时为真")
    status: str | None = Field(description="报告状态，auto 为自动生成，manual 为人工编辑")
    status_label: str | None = Field(description="报告状态显示名")
    updated_at: str | None = Field(description="报告最近更新时间")
    total_length: int = Field(description="报告全文字符数")
    outline: list[ReportHeading] = Field(description="已弃用。默认不解析并返回空列表，显式请求仅识别旧 Markdown 标题")


class RiskReportItem(ReportSummary):
    risk_id: str = Field(description="风险唯一标识，可用于查询详情、事件和已有报告")
    content: str = Field(description="按字符范围读取的原文片段，可能在 HTML 标签中间截断")
    returned_length: int = Field(description="本次返回的正文字符数，可能包含多个不连续章节")
    truncated: bool = Field(description="本段之后是否还有正文可继续读取")
    next_offset: int | None = Field(description="续读偏移，章节提取或已读至末尾时为空")


class GetRiskReportsResponse(RiskBatchResponse):
    items: list[RiskReportItem] = Field(description="按风险返回报告状态和正文，无报告的可见风险也保留条目")


_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*)|$)")


def report_outline(content: str) -> list[dict]:
    """按原文字符定位 ATX 标题，围栏结束符须同类且不短于起始符。"""
    outline = []
    fence = ""
    offset = 0
    for line in content.splitlines(keepends=True):
        start = offset
        offset += len(line)
        line = line.rstrip("\r\n")
        marker = _FENCE.match(line)
        if marker:
            token, rest = marker.groups()
            if fence:
                if token.startswith(fence) and not rest.strip():
                    fence = ""
            elif token[0] != "`" or "`" not in rest:
                fence = token
            continue
        heading = _HEADING.match(line)
        if not fence and heading:
            title = re.sub(r"(?:^|[ \t]+)#+$", "", (heading[2] or "").strip())
            outline.append({"index": len(outline), "level": len(heading[1]), "title": title, "offset": start})
    return outline


def load_reports(risks: list[Risk], include_outline: bool, read_content: bool = False) -> dict:
    """详情与报告共用报告存在性、生成锁及大纲口径。"""
    locks = {risk.risk_id: RISK_RENDER_LOCK_KEY.format(risk_id=risk.risk_id) for risk in risks}
    active = cache.get_many(list(locks.values())) if locks else {}
    queryset = RiskReport.objects.all()
    if not include_outline and not read_content:
        queryset = queryset.defer("content").annotate(content_length=Length("content"))
    reports = queryset.in_bulk(list(locks))
    result = {}
    for risk_id, lock in locks.items():
        report = reports.get(risk_id)
        content = report.content if report and (include_outline or read_content) else ""
        result[risk_id] = {
            "has_report": report is not None,
            "report_generating": active.get(lock) is not None,
            "status": report.status if report else None,
            "status_label": str(report.get_status_display()) if report else None,
            "updated_at": report.updated_at.isoformat() if report and report.updated_at else None,
            "total_length": getattr(report, "content_length", len(content)),
            "outline": report_outline(content) if include_outline else [],
        }
        if read_content:
            result[risk_id]["content"] = content
    return result


def get_risk_reports(params: GetRiskReportsRequest, risks: list[Risk]) -> dict:
    sections = sorted(set(params.section_indices)) if params.section_indices else None
    # 即使调用者不需要返回大纲，按章节取正文仍要用大纲定位原文边界。
    reports = load_reports(risks, params.include_outline or sections is not None, read_content=True)
    items = []
    for risk_id, report in reports.items():
        content = report.pop("content")
        next_offset = None
        if sections is not None:
            starts = [heading["offset"] for heading in report["outline"]]
            if report["has_report"] and sections[-1] >= len(starts):
                raise ValueError(f"风险 {risk_id} 的章节序号超出大纲范围")
            starts.append(len(content))
            content = "".join(content[starts[i] : starts[i + 1]] for i in sections) if report["has_report"] else ""
        else:
            end = params.offset + params.limit if params.limit else len(content)
            if end < len(content):
                next_offset = end
            content = content[params.offset : end]
        if not params.include_outline:
            report["outline"] = []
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
