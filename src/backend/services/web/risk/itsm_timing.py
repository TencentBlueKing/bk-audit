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


from bk_resource import api
from blueapps.utils.logger import logger

from apps.itsm.constants import TicketStatus
from services.web.risk.constants import ItsmVersion, SyncSource, TicketNodeStatus
from services.web.risk.models import TicketNode
from services.web.risk.utils.utils import parse_sops_time


def _approval_result(status: dict) -> str:
    current = status.get("current_status")
    if current in TicketStatus.get_failed_status():
        return "failed"
    if current in TicketStatus.get_success_status():
        return {True: "approved", False: "rejected"}.get(status.get("approve_result"), "unknown")
    return "running"


def itsm_timing(node: TicketNode) -> dict:
    """只读已保存的快照，历史工单没有首次写入时间时保留空值。"""
    process = node.process_result or {}
    ticket = process.get("ticket") or {}
    status = process.get("status") or {}
    key = "sn" if node.itsm_version == ItsmVersion.V3 else "id"
    external_id = str(ticket.get(key) or "") or None
    result = _approval_result(status)
    if node.status == TicketNodeStatus.FINISHED and result == "running":
        result = "unknown"
    # 历史审批的终态由工单快照确认，缺失计时只影响耗时样本的有效性。
    reason = node.terminal_reason
    if not reason and status.get("current_status") in TicketStatus.get_finished_status():
        reason = "terminal"
    return {
        "external_id": external_id,
        "pa_id": node.pa_id,
        "result": result,
        "external_started_at": node.external_started_at,
        "external_finished_at": node.external_finished_at,
        "local_finished_at": node.local_finished_at,
        "sync_source": node.sync_source or (SyncSource.UNKNOWN if reason else None),
        "terminal_reason": reason,
    }


def load_itsm_times(node: TicketNode):
    """审批结果接口不含终态时间，V3 通过同一 sn 的工单详情补齐。"""
    if node.itsm_version == ItsmVersion.V4:
        status = node.process_result["status"]
        return parse_sops_time(status.get("submitted_at")), parse_sops_time(status.get("finished_at"))
    sn = node.process_result["ticket"]["sn"]
    try:
        detail = api.bk_itsm.get_ticket_info(sn=sn)
    except Exception:  # NOCC:broad-except(补充时间失败不影响审批状态回写)
        logger.exception("[ITSM] failed to read ticket info, sn=%s", sn)
        return None, None
    if detail.get("sn") != sn or detail.get("current_status") != node.process_result["status"]["current_status"]:
        return None, None
    return parse_sops_time(detail.get("create_at")), parse_sops_time(detail.get("end_at"))
