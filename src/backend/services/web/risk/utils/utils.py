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
software distributed under the License is distributed on an
"AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

import datetime
import logging
import random
from typing import List, Optional, Set

from bk_resource import api
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from django.utils.translation import gettext_lazy
from rest_framework.settings import api_settings

from apps.sops.constants import SOPSConstantSourceType, SOPSTaskStatus

logger = logging.getLogger("celery")


def is_user_input_constant(constant: dict) -> bool:
    """创建任务时需要覆盖的用户入参。

    标准运维里 show 才是执行参数。custom 与从节点输入勾选出来的 component_inputs
    都取创建任务时传入的值；component_outputs 绑定节点输出，隐藏变量保留模板绑定。
    """

    return (
        constant.get("show_type") == "show" and constant.get("source_type") in SOPSConstantSourceType.user_input_types()
    )


def build_pa_constants(template_constants: dict, values: dict) -> List[dict]:
    """
    组装执行记录详情展示用的套餐入参快照 [{key, name, value}]

    template_constants: get_template_info 返回的 pipeline_tree.constants（变量定义，用于取显示名并过滤非入参）
    values: 实际下发给 SOPS 的 constants（渲染后的终值）

    只保留真实发出的用户入参：模板里有定义但非用户入参（节点输出/隐藏变量）跳过；
    模板定义取不到时（模板接口异常）不丢弃，显示名退化为 key，保证快照不为空。
    """

    known = {c.get("key"): c for c in (template_constants or {}).values() if isinstance(c, dict)}
    snapshot: List[dict] = []
    for key, value in (values or {}).items():
        constant = known.get(key)
        if constant and not is_user_input_constant(constant):
            continue
        snapshot.append({"key": key, "name": (constant or {}).get("name") or key, "value": value})
    return snapshot


def parse_sops_time(value) -> Optional[datetime.datetime]:
    """
    解析 SOPS 状态里的时间字段（源格式或 ISO 格式，均可能出现在 JSONField 回读值中）

    统一返回当前时区 aware 时间：同一份状态里任务级时间常带 +0800 偏移、节点级常不带，
    一律补全时区后才能正确比较 / 求差（否则抛 can't compare/subtract naive and aware）。
    """
    if not value or not isinstance(value, str):
        return None
    value = value.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S"):
        try:
            parsed = datetime.datetime.strptime(value, fmt)
            break
        except ValueError:
            continue
    else:
        try:
            parsed = datetime.datetime.fromisoformat(value)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        # 不带偏移的串按本地时间解释
        return timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed.astimezone(timezone.get_current_timezone())


def format_sops_time(value) -> str:
    """
    SOPS 时间串 → 展示格式（本地墙钟 %Y-%m-%d %H:%M:%S，不带时区偏移）

    偏移仅用于解析确定时刻，展示统一去掉，与 start_time / risk_time 等平台展示格式对齐；
    解析失败时原样返回，避免吞数据。
    """
    if not value or not isinstance(value, str):
        return ""
    parsed = parse_sops_time(value)
    if parsed is None:
        return value.strip()
    return parsed.strftime(api_settings.DATETIME_FORMAT)


def _resolve_task_start_raw(status_info: dict) -> Optional[str]:
    """任务开始时间：优先任务级 start_time，缺失时取所有节点最早开始时间。"""
    raw = status_info.get("start_time")
    if raw:
        return raw
    parsed = [
        (parse_sops_time(node.get("start_time")), node.get("start_time")) for node in iter_status_nodes(status_info)
    ]
    candidates = [item for item in parsed if item[0]]
    return min(candidates, key=lambda item: item[0])[1] if candidates else None


def _resolve_task_finish_raw(status_info: dict) -> Optional[str]:
    """任务结束时间：优先任务级 finish_time，缺失时按终态选择节点结束时间。

    失败终态优先取失败节点的 finish_time（流程在失败节点处停止）；
    其他情况取所有节点最晚的 finish_time，保证耗时和结束时间展示同源。
    """
    raw = status_info.get("finish_time")
    if raw:
        return raw
    nodes = list(iter_status_nodes(status_info))
    failed_nodes = [
        node for node in nodes if node.get("state") in SOPSTaskStatus.get_failed_status() and node.get("finish_time")
    ]
    if status_info.get("state") in SOPSTaskStatus.get_failed_status() and failed_nodes:
        candidates = failed_nodes
    else:
        candidates = [node for node in nodes if node.get("finish_time")]
    parsed = [(parse_sops_time(node.get("finish_time")), node.get("finish_time")) for node in candidates]
    valid = [item for item in parsed if item[0]]
    return max(valid, key=lambda item: item[0])[1] if valid else None


def resolve_task_times(status_info: dict):
    """与执行记录共用实际时间解析，运行中只采集开始时间。"""
    start = parse_sops_time(_resolve_task_start_raw(status_info))
    finish = None
    if status_info.get("state") in SOPSTaskStatus.get_finished_status():
        finish = parse_sops_time(_resolve_task_finish_raw(status_info))
    return start, finish


def calc_task_duration(status_info: dict) -> Optional[int]:
    """耗时（秒）：SOPS 任务实际 start_time/finish_time 之差；未结束/缺失返回 None

    只有任务到达终态才计算耗时：执行中的任务即使已有子节点结束，也不能提前算出耗时，
    否则会带着非空 duration 参与已完成记录排序。
    """
    status_info = status_info or {}
    if status_info.get("state") not in SOPSTaskStatus.get_finished_status():
        return None
    start, finish = resolve_task_times(status_info)
    if start and finish:
        return int((finish - start).total_seconds())
    return None


def calc_task_finish_time(status_info: dict) -> str:
    """任务结束时间：与 calc_task_duration 使用同一套终态结束时间解析。

    展示输出统一为本地 %Y-%m-%d %H:%M:%S（SOPS 原始串的时区偏移不透传）。
    """
    finish = _resolve_task_finish_raw(status_info or {})
    return format_sops_time(finish) if finish else ""


def calc_task_start_time(status_info: dict) -> str:
    """任务开始时间：与 calc_task_duration 使用同一套开始时间解析。

    展示输出统一为本地 %Y-%m-%d %H:%M:%S（SOPS 原始串的时区偏移不透传）。
    """
    start = _resolve_task_start_raw(status_info or {})
    return format_sops_time(start) if start else ""


def calc_task_start_timestamp(status_info: dict) -> Optional[float]:
    """任务开始时间戳（epoch 秒）：与 calc_task_start_time 使用同一套开始时间解析。

    用于把实际开始时间物化到 TicketNode，供执行记录筛选/排序使用；无法解析时返回 None。
    """
    start = parse_sops_time(_resolve_task_start_raw(status_info or {}))
    return start.timestamp() if start else None


def extract_attempt_records(status_info: dict, retried_node_ids: Optional[Set[str]] = None) -> list:
    """从 SOPS 状态中提取子节点尝试记录（重试快照与执行记录详情共用同一形状）

    递归遍历：失败节点可能嵌套在子流程里，只取顶层 children 会漏掉真正的失败节点。
    error_message 由终态同步 / 重试前调用 fill_failure_info 回源写入。
    start_time/end_time 输出统一为本地 %Y-%m-%d %H:%M:%S（不带时区偏移）。

    retried_node_ids：被重试的节点 ID 集合，命中则该条记录 retried=True。
    - 重试快照传入"本次实际重试的节点"，标记本次重试命中了谁；
    - 执行记录详情传入"历史上被重试过的节点"并集，标记该节点是否被重试过。
    快照保持全量（含成功/未执行节点），仅用该标记区分，避免丢失首次执行的完整现场。
    """
    attempts = []
    retried_node_ids = set(retried_node_ids or ())

    def _walk(node: dict) -> None:
        for node_id, child in (node.get("children") or {}).items():
            if not isinstance(child, dict):
                continue
            attempts.append(
                {
                    "node_id": node_id,
                    "node_name": child.get("name") or "",
                    "state": child.get("state") or "",
                    "start_time": format_sops_time(child.get("start_time") or ""),
                    "end_time": format_sops_time(child.get("finish_time") or ""),
                    "duration": child.get("elapsed_time") or 0,
                    "error_message": child.get("error_message") or "",
                    # 重试写入侧用的是 child["id"]，这里遍历用的是 children 的 key，
                    # 理论上两者相同，仍按任一命中处理，避免口径差异导致标记丢失
                    "retried": node_id in retried_node_ids or child.get("id") in retried_node_ids,
                }
            )
            _walk(child)

    _walk(status_info or {})
    return attempts


DEFAULT_FAILURE_HINT = gettext_lazy("任务执行失败")
FAILURE_HINT_MAX_LEN = 200
# 回源取节点错误时最多查询的失败节点数（避免子流程里大量失败节点打爆 SOPS）
MAX_FETCH_ERROR_NODES = 5


def iter_status_nodes(node: dict):
    """深度遍历 SOPS 任务状态树（失败节点可能嵌套在子流程里）"""
    for child in (node.get("children") or {}).values():
        if not isinstance(child, dict):
            continue
        yield child
        yield from iter_status_nodes(child)


def fill_failure_info(status: dict, task_id: str = "", generic=DEFAULT_FAILURE_HINT) -> str:
    """
    补全失败信息：回写逐节点错误 + 返回记录级失败提示（原地修改 status 并返回提示文本）

    一次完成两件事（写入点共用：终态同步 / 重试前快照 / 建单 / 测试轮询）：
    - 写 error_message：SOPS get_task_status 不返回错误文本（只在 get_node_data 的 ex_data 里），
      对失败节点回源取错误并写入 status.children[].error_message，
      供执行记录详情 / 重试快照的 attempts 展示逐节点失败原因；
    - 写 failure_hint：返回第一个取到错误的失败节点文本（截 FAILURE_HINT_MAX_LEN）作记录级摘要，
      由写入点落库 TicketNode.process_result["failure_hint"]，查询层只读该字段。

    语义边界：已回写过 error_message 的节点不再回源（读已存优先）；单节点回源失败静默跳过；
    全部取不到返回 generic；最多回源 MAX_FETCH_ERROR_NODES 个失败节点。
    """

    def _extract_error_texts(node_data: dict) -> List[str]:
        """get_node_data 响应里的错误文本：真实错误在顶层 ex_data / error_message；
        outputs 可能是 [{key, value}] 或 {key: value}，仅取错误类键"""
        texts: List[str] = []
        for key in ("ex_data", "error_message"):
            value = str(node_data.get(key) or "").strip()
            if value:
                texts.append(value)
        outputs = node_data.get("outputs") or {}
        if isinstance(outputs, list):
            items = [(item.get("key"), item.get("value")) for item in outputs if isinstance(item, dict)]
        else:
            items = list(outputs.items())
        for key, value in items:
            value = str(value or "").strip()
            if value and ("error" in str(key).lower() or "ex_data" in str(key).lower()):
                texts.append(value)
        return texts

    if not status:
        return str(generic)
    failed_states = {s.value for s in SOPSTaskStatus.get_failed_status()}
    failed_children = [
        child for child in iter_status_nodes(status) if child.get("state") in failed_states and child.get("id")
    ]
    hint = ""
    fetch_quota = MAX_FETCH_ERROR_NODES
    for child in failed_children:
        error_message = str(child.get("error_message") or "").strip()
        if not error_message and task_id and fetch_quota > 0:
            fetch_quota -= 1
            try:
                node_data = (
                    api.bk_sops.get_node_data(
                        task_id=task_id, bk_biz_id=settings.DEFAULT_BK_BIZ_ID, node_id=str(child["id"])
                    )
                    or {}
                )
            except Exception:  # NOCC:broad-except(单节点取错失败不影响其余节点)
                logger.warning("[FailureHint] Fetch node data failed, task_id=%s node_id=%s", task_id, child["id"])
                node_data = {}
            texts = _extract_error_texts(node_data)
            if texts:
                error_message = "\n".join(dict.fromkeys(texts)).strip()
                child["error_message"] = error_message
        if error_message and not hint:
            hint = error_message
    return hint[:FAILURE_HINT_MAX_LEN] if hint else str(generic)


def _callback_prefix() -> str:
    return (settings.BKAUDIT_CALLBACK_URL_PREFIX or "").rstrip("/")


def build_sops_task_callback_url(token: str) -> str:
    return f"{_callback_prefix()}/risk/sops_task_callback/{token}/"


def build_itsm_approve_callback_url() -> str:
    return f"{_callback_prefix()}/risk_approve_callback/callback/"


_CALLBACK_PENDING_PREFIX = "risk:callback:pending:"
_CALLBACK_RETRY_PREFIX = "risk:callback:retry:"
_CALLBACK_PENDING_TIMEOUT = 300


def mark_callback_pending(token: str) -> None:
    """建单前登记 token，用于处理回调早于 TicketNode 落库的竞态。"""

    if token:
        cache.set(f"{_CALLBACK_PENDING_PREFIX}{token}", 1, timeout=_CALLBACK_PENDING_TIMEOUT)


def is_callback_pending(token: str) -> bool:
    return bool(token and cache.get(f"{_CALLBACK_PENDING_PREFIX}{token}"))


def store_callback_retry(token: str, payload: dict) -> None:
    if token:
        cache.set(f"{_CALLBACK_RETRY_PREFIX}{token}", payload, timeout=_CALLBACK_PENDING_TIMEOUT)


def flush_pending_callback(token: str, *, source: str) -> Optional[dict]:
    """节点落库提交后，若此前已有回调到达则补投一次同步。"""

    if not token:
        return None
    payload = cache.get(f"{_CALLBACK_RETRY_PREFIX}{token}")
    if payload is None:
        # 回调尚未写入 retry 时保留 pending，交给后续回调或 on_commit flush 消费。
        return None
    from services.web.risk.models import TicketNode

    node = TicketNode.objects.filter(callback_token=token).order_by("-timestamp").first()
    if node is None:
        return None
    cache.delete(f"{_CALLBACK_RETRY_PREFIX}{token}")
    cache.delete(f"{_CALLBACK_PENDING_PREFIX}{token}")
    task_success = None
    if source == "sops":
        task_id = str((payload or {}).get("task_id") or "")
        if task_id and node.sops_task_id and node.sops_task_id != task_id:
            logger.warning(
                "[TicketCallback] pending payload task_id mismatch, token=%s task_id=%s node_task_id=%s",
                token[:8],
                task_id,
                node.sops_task_id,
            )
            return {"result": True, "handled": False}
        raw_task_success = (payload or {}).get("task_success")
        if isinstance(raw_task_success, bool):
            task_success = raw_task_success
    elif source == "itsm":
        ticket_id = str(((payload or {}).get("ticket") or {}).get("id") or "")
        if ticket_id and node.itsm_ticket_id and node.itsm_ticket_id != ticket_id:
            logger.warning(
                "[TicketCallback] pending payload ticket_id mismatch, token=%s ticket_id=%s node_ticket_id=%s",
                token[:8],
                ticket_id,
                node.itsm_ticket_id,
            )
            return {"result": True, "handled": False}
    return dispatch_node_sync(node, source=source, task_success=task_success)


CALLBACK_RETRY_GRACE_SECONDS = 30


def get_execution_round(process_result: Optional[dict]) -> int:
    try:
        return max(int((process_result or {}).get("execution_round") or 1), 1)
    except (TypeError, ValueError):
        return 1


def get_retry_grace_remaining(process_result: Optional[dict], grace_seconds: int = CALLBACK_RETRY_GRACE_SECONDS) -> int:
    last_retry_at = (process_result or {}).get("last_retry_at")
    if last_retry_at is None:
        return 0
    try:
        elapsed = max(timezone.now().timestamp() - float(last_retry_at), 0)
    except (TypeError, ValueError):
        return 0
    return max(int(grace_seconds - elapsed), 0)


def is_sops_terminal_state(state: Optional[str]) -> bool:
    return state in SOPSTaskStatus.get_finished_status()


SOP_STATUS_WRITE_APPLY = "apply"
SOP_STATUS_WRITE_CONFLICT = "conflict"
SOP_STATUS_WRITE_TERMINAL_KEEP = "terminal_keep"
SOP_STATUS_WRITE_RETRY_GRACE = "retry_grace"
SOP_STATUS_WRITE_ROUND_MISMATCH = "round_mismatch"


def is_sops_terminal_conflict(existing_status: Optional[dict], incoming_status: Optional[dict]) -> bool:
    existing_state = (existing_status or {}).get("state")
    incoming_state = (incoming_status or {}).get("state")
    if not (is_sops_terminal_state(existing_state) and is_sops_terminal_state(incoming_state)):
        return False
    if existing_state == incoming_state:
        return False
    # FAILED 可能只是回调暂记，同轮权威查询可将其细化为 REVOKED/EXPIRED；成功终态始终受保护。
    if existing_state == SOPSTaskStatus.FAILED.value and incoming_state in (
        SOPSTaskStatus.REVOKED.value,
        SOPSTaskStatus.EXPIRED.value,
    ):
        return False
    return True


def resolve_sops_status_write_decision(
    process_result: Optional[dict],
    existing_status: Optional[dict],
    incoming_status: Optional[dict],
    *,
    expected_execution_round: Optional[int] = None,
) -> str:
    """统一判定 SOPS 状态是否可写回，避免旧轮次/旧终态覆盖已确认结果。"""

    if expected_execution_round is not None and get_execution_round(process_result) != expected_execution_round:
        return SOP_STATUS_WRITE_ROUND_MISMATCH
    existing_state = (existing_status or {}).get("state")
    incoming_state = (incoming_status or {}).get("state")
    if is_sops_terminal_conflict(existing_status, incoming_status):
        return SOP_STATUS_WRITE_CONFLICT
    if is_sops_terminal_state(existing_state) and not is_sops_terminal_state(incoming_state):
        return SOP_STATUS_WRITE_TERMINAL_KEEP
    if incoming_state in SOPSTaskStatus.get_failed_status() and get_retry_grace_remaining(process_result) > 0:
        return SOP_STATUS_WRITE_RETRY_GRACE
    return SOP_STATUS_WRITE_APPLY


def apply_sops_status_to_node(
    node,
    status: dict,
    *,
    task_id: str = "",
    failure_hint: Optional[str] = None,
    mark_node_status: bool = True,
) -> None:
    """统一回填 SOPS 状态及展示字段（failure_hint/duration/sops_start_time/节点状态）。"""

    node.process_result = node.process_result or {}
    node.process_result["status"] = status
    if status.get("state") in SOPSTaskStatus.get_failed_status():
        node.process_result["failure_hint"] = (
            failure_hint if failure_hint is not None else fill_failure_info(status, task_id=task_id)
        )
    else:
        node.process_result.pop("failure_hint", None)
    duration = calc_task_duration(status)
    node.process_result["duration"] = duration
    node.duration = duration
    start_ts = calc_task_start_timestamp(status)
    node.sops_start_time = start_ts if start_ts is not None else (node.sops_start_time or node.timestamp)
    if mark_node_status:
        from services.web.risk.constants import TicketNodeStatus

        node.status = (
            TicketNodeStatus.FINISHED if is_sops_terminal_state(status.get("state")) else TicketNodeStatus.RUNNING
        )


def dispatch_node_sync(node, *, source: str, task_success: Optional[bool] = None) -> dict:
    """回调只做触发器：定位到节点后异步复用 sync_one_auto_result 拉取最新状态。"""

    from services.web.risk.constants import TicketNodeStatus

    if node is None:
        logger.warning("[TicketCallback] node not found, source=%s", source)
        return {"result": True, "handled": False}
    if node.status == TicketNodeStatus.FINISHED:
        return {"result": True, "handled": False}
    execution_round = get_execution_round(getattr(node, "process_result", None))
    result_key = "query" if task_success is None else str(bool(task_success))
    dispatch_key = f"risk:callback:dispatch:{source}:{node.id}:{execution_round}:{result_key}"
    if not cache.add(dispatch_key, 1, timeout=30):
        logger.info(
            "[TicketCallback] duplicate callback ignored, source=%s node_id=%s round=%s result=%s",
            source,
            node.id,
            execution_round,
            result_key,
        )
        return {"result": True, "handled": False}
    if source == "sops" and task_success is not None:
        from services.web.risk.tasks import apply_sops_task_callback

        apply_sops_task_callback.apply_async(
            kwargs={
                "node_id": str(node.id),
                "callback_success": task_success,
                "execution_round": execution_round,
            },
            countdown=random.uniform(0, 2),
        )
        return {"result": True, "handled": True}
    from services.web.risk.tasks import sync_one_auto_result

    sync_one_auto_result.apply_async(
        kwargs={"node_id": str(node.id), "source": "callback"},
        countdown=random.uniform(0, 2),
    )
    return {"result": True, "handled": True}
