# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://opensource.org/licenses/MIT
Unless required applicable law or agreed to in writing,
software distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

import datetime
import logging
import uuid

from bk_resource import api
from bk_resource.base import Resource
from django.conf import settings
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy
from rest_framework import serializers
from rest_framework.settings import api_settings

from apps.audit.resources import AuditMixinResource
from apps.sops.constants import SOPSTaskStatus
from core.models import get_request_username
from services.web.risk.bksec.constants import (
    BKSEC_REQUIRED_FIELD_KEYS,
    BKSEC_TEST_NODE_SCAN_LIMIT,
)
from services.web.risk.bksec.service import (
    build_ticket_preview,
    ensure_bksec_enabled,
    ensure_preset_pa,
    fetch_risk_access_items,
    parse_bksec_config,
    prepare_test_constants,
)
from services.web.risk.constants import BkSecPushStatus, TicketNodeStatus
from services.web.risk.external_timing import EXTERNAL_UPDATE_FIELDS, update_sops_timing
from services.web.risk.models import Risk, TicketNode
from services.web.risk.permissions import (
    ensure_risk_view_permission,
    ensure_strategy_edit_permission,
    find_bksec_test_node_by_task_id,
    strategy_id_of_risk,
)
from services.web.risk.serializers import (
    GetTaskStatusReqSerializer,
    ListBkSecProjectsReqSerializer,
    ListBkSecProjectsResponseSerializer,
    PreviewTicketReqSerializer,
    PreviewTicketResponseSerializer,
    ReportBkSecTicketSentReqSerializer,
    ReportBkSecTicketSentResponseSerializer,
    SendTestTicketReqSerializer,
    SendTestTicketResponseSerializer,
)
from services.web.risk.utils import (
    SOP_STATUS_WRITE_APPLY,
    apply_sops_status_to_node,
    build_pa_constants,
    build_sops_task_callback_url,
    calc_task_duration,
    fill_failure_info,
    flush_pending_callback,
    get_execution_round,
    mark_callback_pending,
    resolve_sops_status_write_decision,
)
from services.web.strategy_v2.models import Strategy

logger = logging.getLogger("celery")


class BkSecResourceMeta(Resource):
    tags = ["BkSec"]


class TicketResourceMeta(AuditMixinResource):
    tags = ["Ticket"]


class ListBkSecProjects(BkSecResourceMeta):
    """
    查询 BKSEC 项目及其风险类型（策略页下拉，一次返回两级）

    用户身份拉取有权限的项目，再逐项目取其风险类型后拼接，前端只调一次即可拿到完整下拉树。

    串行而非并发：项目量很小（<=5），且 risk_access 有 10/s 的分布式限流（按类名共用一个桶），
    并发并不能突破该上限，串行反而更可控。
    单项目拉取失败只让该项目 risk_types 为空并记日志，不影响其他项目返回。
    """

    name = gettext_lazy("查询BKSEC项目及风险类型列表")

    RequestSerializer = ListBkSecProjectsReqSerializer
    ResponseSerializer = ListBkSecProjectsResponseSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        from apps.feature.constants import FeatureTypeChoices
        from apps.feature.handlers import FeatureHandler

        if not FeatureHandler(FeatureTypeChoices.BKSEC).check():
            return []
        # 项目列表用户身份实时拉取、不缓存：用户的项目权限会变化，缓存会让已失效的项目继续可选
        projects = api.bk_sec.project_choices() or []
        is_formal = validated_request_data.get("is_formal") or ""
        keyword = (validated_request_data.get("name__icontains") or "").strip().lower()
        result = []
        for project in projects:
            if not isinstance(project, dict):
                continue
            project_id = str(project.get("id", ""))
            project_name = str(project.get("name") or "").lower()
            try:
                # 风险类型按 项目 + is_formal + 身份 维度缓存；用户身份调用，网关按数据域出数据
                items = fetch_risk_access_items(project_id=project_id, is_formal=is_formal, as_platform=False)
            except Exception as err:  # NOCC:broad-except(单项目失败降级为空，不影响其他项目)
                logger.warning(
                    "[BkSec] 项目 %s 风险类型拉取失败，该项目下拉为空: %s",
                    project_id,
                    err,
                )
                items = []
            risk_types = [_normalize_risk_type(item) for item in items if isinstance(item, dict)]
            # 名称过滤在本地做：缓存键不含关键字，否则不同关键字互相污染缓存。
            # 同一关键字取并集，项目名始终保留：
            # - 项目名命中：该项目下全部风险类型
            # - 仅风险类型名命中：所属项目 + 命中的风险类型
            # - 两边都不命中：不返回该项目
            name_matched = bool(keyword) and keyword in project_name
            if keyword and not name_matched:
                risk_types = [rt for rt in risk_types if keyword in (rt.get("risk_type_name") or "").lower()]
                if not risk_types:
                    continue
            result.append(
                {
                    "id": project_id,
                    "name": project.get("name", "") or "",
                    "risk_types": risk_types,
                }
            )
        return result


class PreviewTicket(TicketResourceMeta):
    """
    预览工单（按 BKSEC 配置 + 指定样例风险单渲染，不实际发送）

    配置来源二选一：
    - 传 bksec_config：用前端当前表单配置（策略页保存前预览）；
    - 不传：按风险所属策略反查已保存的 bksec_config（手动发单列表预览）。
    """

    name = gettext_lazy("预览工单")

    RequestSerializer = PreviewTicketReqSerializer
    ResponseSerializer = PreviewTicketResponseSerializer

    def perform_request(self, validated_request_data):
        risk = get_object_or_404(Risk, risk_id=validated_request_data["risk_id"])
        bksec_config = validated_request_data.get("bksec_config")
        if bksec_config:
            config = parse_bksec_config(bksec_config)
        else:
            from services.web.risk.bksec.rules import load_bksec_config

            config = load_bksec_config(getattr(risk, "strategy", None))
            if config is None or not config.enabled:
                raise serializers.ValidationError(gettext_lazy("该风险所属策略未开启 BKSEC 安全工单"))
        return build_ticket_preview(config, risk)


class SendTestTicket(TicketResourceMeta):
    """
    发送测试工单（经 SOPS 真实通道推送，仅发给指定接收人，不影响正式派单）

    测试结果即生产路径的验证；任务状态由前端轮询 get_task_status 接口获取。
    配置来源二选一（用于支持保存前测试）：
    - 传 bksec_config：用前端当前表单配置（未保存也可测试）；
    - 不传：从风险单反查已保存的策略 BKSEC 配置。
    """

    name = gettext_lazy("发送测试工单")

    RequestSerializer = SendTestTicketReqSerializer
    ResponseSerializer = SendTestTicketResponseSerializer

    def perform_request(self, validated_request_data):
        # 后端 feature 硬拦截（前端隐藏后仍可能被 API 直接调用）
        ensure_bksec_enabled()
        risk = get_object_or_404(Risk, risk_id=validated_request_data["risk_id"])
        strategy = Strategy.objects.filter(strategy_id=risk.strategy_id).first()
        if strategy is None:
            raise serializers.ValidationError(gettext_lazy("该风险单未关联策略，无法发送测试工单"))
        # 配置来源：前端当前配置（支持未保存配置测试）
        config = parse_bksec_config(validated_request_data["bksec_config"])
        # 测试发送前置（一次性）：必填校验 → 插件 Config 同步（{id}_test）→ 渲染终值入参
        constants = prepare_test_constants(strategy, config, risk, validated_request_data["test_receivers"])
        # 按当前模板 ID 补齐内置套餐；环境变量未配置时无法补齐
        pa = ensure_preset_pa()
        if pa is None:
            raise serializers.ValidationError(gettext_lazy("预置发单套餐未就绪：请配置 BKAPP_BKSEC_SOPS_TEMPLATE_ID"))
        # 经预置套餐模板创建并启动测试任务（与正式发送同一通道、同一入参结构）。
        # 注意：插件侧错误（Config 缺失/白名单/参数格式）发生在 SOPS 异步执行阶段，
        # 此处只能捕获 SOPS 调用自身的失败（网络/鉴权），插件错误由 get_task_status 轮询侧转换提示
        task_name = "【测试】{}_{}".format(pa.name, int(datetime.datetime.now().timestamp() * 1000))
        create_params = {
            "name": task_name,
            "constants": constants,
            "bk_biz_id": settings.DEFAULT_BK_BIZ_ID,
            "template_id": pa.sops_template_id,
        }
        callback_token = ""
        if settings.BKAUDIT_CALLBACK_URL_PREFIX:
            callback_token = uuid.uuid4().hex
            mark_callback_pending(callback_token)
            create_params["callback_url"] = build_sops_task_callback_url(callback_token)
            create_params["callback_version"] = "v2"
        try:
            result = api.bk_sops.create_task(**create_params)
            api.bk_sops.start_task(task_id=result["task_id"], bk_biz_id=settings.DEFAULT_BK_BIZ_ID)
        except Exception as err:  # NOCC:broad-except(SOPS 调用失败转友好提示)
            logger.exception("[SendTestTicket] SOPS task create/start failed, risk_id=%s", risk.risk_id)
            raise serializers.ValidationError(gettext_lazy("SOPS 测试任务创建/启动失败：%s") % err)
        # 生成执行记录（is_test=True，与正式单结构一致；风险详情页过滤、处理套餐执行记录可见）
        status = api.bk_sops.get_task_status(task_id=result["task_id"], bk_biz_id=settings.DEFAULT_BK_BIZ_ID)
        # 入参快照：与正式派单同口径，供执行记录详情展示（模板取不到时显示名退化为 key）
        pa_constants = build_pa_constants(self._load_template_constants(pa.sops_template_id), constants)
        node = TicketNode(
            risk_id=risk.risk_id,
            # 真实操作人：便于排查"谁发的测试单"（测试单身份由 is_test 区分，不再占用 operator）
            operator=get_request_username(),
            current_operator=[],
            action="AutoProcess",
            timestamp=datetime.datetime.now().timestamp(),
            sops_task_id=str(result.get("task_id") or ""),
            callback_token=callback_token,
            last_synced_at=timezone.now(),
            time=datetime.datetime.now().strftime(api_settings.DATETIME_FORMAT),
            process_result={
                "task": result,
                "status": status,
                "pa_id": pa.id,
                "pa_name": pa.name,
                "task_name": task_name,
                "trigger": "test",
                # 测试接收人：与 operator 互补，记录本次测试工单实际发给谁
                "test_receivers": validated_request_data["test_receivers"],
                # 套餐入参快照：状态刷新是原地 update 合并，该键不会被冲掉
                "pa_constants": pa_constants,
                "duration": calc_task_duration(status),
            },
            pa_id=pa.id,
            extra={},
            status=TicketNodeStatus.RUNNING,
            is_test=True,
        )
        node.duration = node.process_result["duration"]
        update_sops_timing(node, "creation")
        node.save(force_insert=True)
        if callback_token:
            transaction.on_commit(lambda token=callback_token: flush_pending_callback(token, source="sops"))
        logger.info(
            "[SendTestTicket] SOPS task started, task_id=%s risk_id=%s",
            result.get("task_id"),
            risk.risk_id,
        )
        return {"task": result, "constants": constants}

    @staticmethod
    def _load_template_constants(template_id: int) -> dict:
        """取模板变量定义（仅用于入参显示名）；拉取失败退化为空，快照显示名退化为 key"""

        try:
            template_info = api.bk_sops.get_template_info(template_id=template_id, bk_biz_id=settings.DEFAULT_BK_BIZ_ID)
        except Exception as err:  # NOCC:broad-except(显示名缺失不影响已发出的测试单落记录)
            logger.warning("[SendTestTicket] get_template_info failed, template_id=%s err=%s", template_id, err)
            return {}
        return ((template_info or {}).get("pipeline_tree") or {}).get("constants") or {}


class GetTaskStatus(TicketResourceMeta):
    """
    查询测试任务状态（透传 SOPS 任务状态，供前端轮询至终态）

    两个入口二选一：
    - task_id：会话内轮询（测试发送返回值携带）。必须先命中本地测试节点，再校验该风险所属策略的编辑权限；
    - risk_id：刷新后恢复——task_id 随内存丢失，改用样例风险单 ID 定位本人最近一条测试单，
      用户身份由后端从请求上下文获取，前端无法伪造。命中节点后同样校验策略编辑权限。

    策略编辑通过后，还须按命中节点的 risk_id 校验风险查看权限（与预览、试发入口口径对齐），
    防止同策略编辑者持他人测试任务 ID 越权读取任务状态与节点失败原文。

    未确认是当前用户有权查看的测试节点之前，不回源 SOPS。
    """

    name = gettext_lazy("查询测试任务状态")

    GENERIC_HINT = "任务执行失败，详情请查看 SOPS 任务执行记录"

    RequestSerializer = GetTaskStatusReqSerializer
    # 不挂 ResponseSerializer：返回是 SOPS 任务状态树的动态 flatten，无法与返回同形建模；
    # ResponseSerializer 的安全前提是同形（见 report.GetTaskResult 先例）

    def perform_request(self, validated_request_data):
        task_id = validated_request_data.get("task_id") or ""
        if task_id:
            # 会话内轮询：task_id 必须属于测试节点。正式任务、其它业务任务直接 404，不回源。
            node = find_bksec_test_node_by_task_id(task_id)
            if node is None:
                raise Http404(gettext("测试任务不存在"))
        else:
            # 刷新恢复：按样例风险单 + 当前登录用户定位最近一条测试单，取其 task_id 继续走统一逻辑
            node = self._find_latest_test_node(validated_request_data["risk_id"])
            if node is None:
                return {}
            task_id = str((node.process_result or {}).get("task", {}).get("task_id") or "")
            if not task_id:
                return {}
        ensure_strategy_edit_permission(strategy_id_of_risk(node.risk_id))
        # 回源 SOPS 前校验关联风险查看权限，与预览、试发入口口径对齐，
        # 防止同策略编辑者持他人测试任务 ID 越权读取任务状态与节点失败原文
        ensure_risk_view_permission(node.risk_id)
        expected_execution_round = get_execution_round(node.process_result)
        status = api.bk_sops.get_task_status(task_id=task_id, bk_biz_id=settings.DEFAULT_BK_BIZ_ID)
        result = dict(status)
        # 回传 task_id：strategy_id 恢复场景下前端据此接续后续轮询
        result["task_id"] = task_id
        state = result.get("state")

        # 失败提示：透出失败节点原始错误，供前端展示
        failure_hint = ""
        if state in SOPSTaskStatus.get_failed_status():
            failure_hint = self._build_failure_hint(task_id, result)
            result["failure_hint"] = failure_hint

        # 测试单执行记录状态同步（一次性发送，无轮询任务，由前端查询时更新）
        if node.status != TicketNodeStatus.FINISHED:
            with transaction.atomic():
                node = TicketNode.objects.select_for_update().get(id=node.id)
                if node.status != TicketNodeStatus.FINISHED:
                    existing_status = (node.process_result or {}).get("status") or {}
                    decision = resolve_sops_status_write_decision(
                        node.process_result,
                        existing_status,
                        dict(status),
                        expected_execution_round=expected_execution_round,
                    )
                    if decision == SOP_STATUS_WRITE_APPLY:
                        apply_sops_status_to_node(
                            node,
                            dict(status),
                            task_id=task_id,
                            failure_hint=failure_hint or None,
                            mark_node_status=False,
                        )
                        update_sops_timing(node, "active")
                        node.last_synced_at = timezone.now()
                        node.save(
                            update_fields=[
                                "process_result",
                                *EXTERNAL_UPDATE_FIELDS,
                                "duration",
                                "sops_start_time",
                                "last_synced_at",
                            ]
                        )
                    else:
                        logger.info(
                            "[BkSecTestTaskStatus] skip status write node_id=%s task_id=%s decision=%s",
                            node.id,
                            task_id,
                            decision,
                        )
                        # 轮次不符或重试保护期跳过写入时，响应返回数据库当前有效状态，避免前端误判失败停止轮询。
                        effective_status = (node.process_result or {}).get("status") or {}
                        if effective_status.get("state"):
                            result = dict(effective_status)
                            result["task_id"] = task_id
                            if result.get("state") in SOPSTaskStatus.get_failed_status():
                                stored_hint = (node.process_result or {}).get("failure_hint") or ""
                                if stored_hint:
                                    result["failure_hint"] = stored_hint
        return result

    @staticmethod
    def _find_latest_test_node(risk_id: str):
        """
        按样例风险单+当前登录用户定位最近一条测试单（刷新后恢复轮询用）

        重试会把 operator 更新为最新操作人，故除发起人外还需匹配历史重试人，
        避免"他人重试后本人刷新即定位不到自己的测试单"。
        """
        username = get_request_username()
        candidates = TicketNode.objects.filter(is_test=True, action="AutoProcess", risk_id=risk_id).order_by(
            "-timestamp"
        )[:BKSEC_TEST_NODE_SCAN_LIMIT]
        for node in candidates:
            if node.operator == username:
                return node
            history = (node.process_result or {}).get("retry_history") or []
            if any((item or {}).get("operator") == username for item in history):
                return node
        return None

    def _build_failure_hint(self, task_id: str, status: dict) -> str:
        """失败提示：回源取失败节点错误文本（顺带回写逐节点 error_message），取不到回退通用提示"""
        return fill_failure_info(status, task_id=task_id, generic=self.GENERIC_HINT)


BKSEC_RETIRED_TRACE_LIMIT = 20


def _is_retired_trace(risk: Risk, trace_id: str) -> bool:
    if not trace_id:
        return False
    return trace_id in (risk.bksec_retired_trace_ids or [])


def _retire_trace(risk: Risk, trace_id: str) -> bool:
    """记录被新工单接管的旧 trace，限制长度避免无限增长。"""
    if not trace_id:
        return False
    retired = [str(item) for item in (risk.bksec_retired_trace_ids or []) if item]
    if trace_id in retired:
        return False
    retired.append(str(trace_id))
    risk.bksec_retired_trace_ids = retired[-BKSEC_RETIRED_TRACE_LIMIT:]
    return True


class ReportBkSecTicketSent(BkSecResourceMeta):
    """
    上报 BKSEC 推送/办结状态（发单插件调用）

    - stage=sent（默认）：推单返回 2xx 时置「推送成功」、记录 event/trace，并重置办结标记；
    - stage=finished：WeSec 工单办结回调时置「已办结」，并校验 trace 属于当前推送记录。

    SOPS 侧拿不到「工单真正发出/办结」这些事实，因此由插件主动上报。
    「推送失败」由套餐任务终态失败时置位，不由插件上报。
    """

    name = gettext_lazy("上报BKSEC推送成功")

    RequestSerializer = ReportBkSecTicketSentReqSerializer
    ResponseSerializer = ReportBkSecTicketSentResponseSerializer

    def perform_request(self, validated_request_data):
        risk_id = validated_request_data["risk_id"]
        event_id = (validated_request_data.get("event_id") or "").strip() or None
        trace_id = validated_request_data.get("trace_id") or ""
        stage = validated_request_data.get("stage") or "sent"
        with transaction.atomic():
            risk = Risk.objects.select_for_update().filter(risk_id=risk_id).first()
            if risk is None:
                # 风险单不存在（已清理或 risk_id 有误）时只告警，不影响插件发单主流程
                logger.warning("[ReportBkSecTicketSent] risk not found, risk_id=%s trace_id=%s", risk_id, trace_id)
                raise serializers.ValidationError(gettext_lazy("风险单不存在 => %s") % risk_id)

            if _is_retired_trace(risk, trace_id):
                logger.warning(
                    "[ReportBkSecTicketSent] ignore retired trace, risk_id=%s trace_id=%s stage=%s current_trace=%s",
                    risk_id,
                    trace_id,
                    stage,
                    risk.bksec_push_trace_id,
                )
                return {
                    "risk_id": risk_id,
                    "push_status": risk.bksec_push_status,
                    "ticket_finished": risk.bksec_ticket_finished,
                    "updated": False,
                }

            if stage == "unfinished":
                # 插件发现旧 Callback 未办结时主动上报，只收敛办结标记/trace，不推断最近一次推送结果。
                if risk.bksec_ticket_finished is True:
                    logger.warning(
                        "[ReportBkSecTicketSent] ignore unfinished after finished, risk_id=%s trace_id=%s",
                        risk_id,
                        trace_id,
                    )
                    return {
                        "risk_id": risk_id,
                        "push_status": risk.bksec_push_status,
                        "ticket_finished": True,
                        "updated": False,
                    }
                # 不同 trace 的 unfinished 不能改写当前工单，否则旧工单会把新工单状态收敛回未办结。
                if trace_id and risk.bksec_push_trace_id and trace_id != risk.bksec_push_trace_id:
                    logger.warning(
                        "[ReportBkSecTicketSent] ignore stale unfinished, risk_id=%s old_trace=%s current_trace=%s",
                        risk_id,
                        trace_id,
                        risk.bksec_push_trace_id,
                    )
                    return {
                        "risk_id": risk_id,
                        "push_status": risk.bksec_push_status,
                        "ticket_finished": risk.bksec_ticket_finished,
                        "updated": False,
                    }
                updated = risk.bksec_ticket_finished is not False or (trace_id and risk.bksec_push_trace_id != trace_id)
                if updated:
                    if trace_id:
                        risk.bksec_push_trace_id = trace_id
                    risk.bksec_ticket_finished = False
                    risk.save(update_fields=["bksec_push_trace_id", "bksec_ticket_finished"])
                logger.info(
                    "[ReportBkSecTicketSent] risk_id=%s trace_id=%s stage=unfinished updated=%s",
                    risk_id,
                    trace_id,
                    updated,
                )
                return {
                    "risk_id": risk_id,
                    "push_status": risk.bksec_push_status,
                    "ticket_finished": False,
                    "updated": updated,
                }

            if stage == "finished":
                # 存量数据没有 trace，无法证明是当前工单；保持未知态，不接收任意 trace 的办结上报。
                if not risk.bksec_push_trace_id:
                    logger.warning(
                        "[ReportBkSecTicketSent] legacy finished without trace, risk_id=%s trace_id=%s",
                        risk_id,
                        trace_id,
                    )
                    return {
                        "risk_id": risk_id,
                        "push_status": risk.bksec_push_status,
                        "ticket_finished": risk.bksec_ticket_finished,
                        "updated": False,
                    }
                if trace_id != risk.bksec_push_trace_id:
                    # 旧工单的迟到 finished 只记日志并确认收到，避免插件重试到死信、阻塞后续上报。
                    logger.warning(
                        "[ReportBkSecTicketSent] ignore stale finished, risk_id=%s old_trace=%s current_trace=%s",
                        risk_id,
                        trace_id,
                        risk.bksec_push_trace_id,
                    )
                    return {
                        "risk_id": risk_id,
                        "push_status": risk.bksec_push_status,
                        "ticket_finished": risk.bksec_ticket_finished,
                        "updated": False,
                    }
                updated = risk.bksec_ticket_finished is not True
                if updated:
                    risk.bksec_ticket_finished = True
                    risk.save(update_fields=["bksec_ticket_finished"])
                logger.info(
                    "[ReportBkSecTicketSent] risk_id=%s trace_id=%s stage=finished updated=%s",
                    risk_id,
                    trace_id,
                    updated,
                )
                return {
                    "risk_id": risk_id,
                    "push_status": risk.bksec_push_status,
                    "ticket_finished": True,
                    "updated": updated,
                }

            # 当前工单已有 trace 时，空 trace 的 sent 无法确认归属，视为陈旧上报。
            if risk.bksec_push_trace_id and not trace_id:
                logger.warning(
                    "[ReportBkSecTicketSent] ignore stale sent without trace, risk_id=%s current_trace=%s",
                    risk_id,
                    risk.bksec_push_trace_id,
                )
                return {
                    "risk_id": risk_id,
                    "push_status": risk.bksec_push_status,
                    "ticket_finished": risk.bksec_ticket_finished,
                    "updated": False,
                }

            # 不同 trace 的 sent 只有在上一工单已办结时才允许接管，避免旧 sent 覆盖当前工单。
            if trace_id and risk.bksec_push_trace_id and trace_id != risk.bksec_push_trace_id:
                if risk.bksec_ticket_finished is not True:
                    logger.warning(
                        "[ReportBkSecTicketSent] ignore stale sent, risk_id=%s old_trace=%s current_trace=%s",
                        risk_id,
                        trace_id,
                        risk.bksec_push_trace_id,
                    )
                    return {
                        "risk_id": risk_id,
                        "push_status": risk.bksec_push_status,
                        "ticket_finished": risk.bksec_ticket_finished,
                        "updated": False,
                    }

            # 同一 trace 的重复 sent（已完成工单）不重置办结标记；新 trace 视为新工单。
            same_finished_ticket = (
                risk.bksec_ticket_finished is True and risk.bksec_push_trace_id and trace_id == risk.bksec_push_trace_id
            )
            updated = (
                risk.bksec_push_status != BkSecPushStatus.SUCCESS
                or (event_id is not None and risk.bksec_push_event_id != event_id)
                or (trace_id and risk.bksec_push_trace_id != trace_id)
                or (not same_finished_ticket and risk.bksec_ticket_finished is not False)
            )
            if updated:
                risk.bksec_push_status = BkSecPushStatus.SUCCESS
                risk.bksec_push_event_id = event_id
                retired_changed = False
                if not same_finished_ticket:
                    old_trace = risk.bksec_push_trace_id
                    if old_trace and old_trace != trace_id:
                        retired_changed = _retire_trace(risk, old_trace)
                    risk.bksec_push_trace_id = trace_id or risk.bksec_push_trace_id
                    risk.bksec_ticket_finished = False
                update_fields = [
                    "bksec_push_status",
                    "bksec_push_event_id",
                    "bksec_push_trace_id",
                    "bksec_ticket_finished",
                ]
                if retired_changed:
                    update_fields.append("bksec_retired_trace_ids")
                risk.save(update_fields=update_fields)
            logger.info(
                "[ReportBkSecTicketSent] risk_id=%s trace_id=%s event_id=%s stage=sent updated=%s",
                risk_id,
                trace_id,
                event_id,
                updated,
            )
            return {
                "risk_id": risk_id,
                "push_status": risk.bksec_push_status,
                "ticket_finished": risk.bksec_ticket_finished,
                "updated": updated,
            }


def _extract_risk_access_fields(item: dict) -> list:
    """
    从风险类型对象中抽取工单字段 schema（risk_access_fields）
    入参示例（来自 BKSEC risk_access_list API）：
    {
        "id": 159,
        "name": "云账号未启用MFA",
        "is_formal": True,
        "risk_access_fields": [
            {"id": 9, "key": "submitter", "name": "提单人", "sequence": 0, "storage_type": "STRING",
             "source_type": "CUSTOM", "unique": False},
        ]
    }

    返回值示例：
    [
        {"key": "target", "name": "风险资产信息", "required": True, "type": "string"},
        {"key": "submitter", "name": "提单人", "required": False, "type": "string"},
    ]

    排序：必填字段前置（配置页先填必填），必填组内按 BKSEC_REQUIRED_FIELD_KEYS 声明顺序
    （target → target_type → operator，三个独立入参的业务语义顺序）；
    非必填组内保持接口返回顺序，避免不同风险类型的可选字段顺序无谓跳动。
    """
    if not isinstance(item, dict):
        return []
    raw_fields = item.get("risk_access_fields") or item.get("fields") or []
    fields = []
    if isinstance(raw_fields, list):
        for f in raw_fields:
            if not isinstance(f, dict):
                continue
            key = f.get("key", "")
            fields.append(
                {
                    "key": key,
                    "name": f.get("name", "") or f.get("label", ""),
                    "required": key in BKSEC_REQUIRED_FIELD_KEYS,
                    # 类型归一：接口给的是 storage_type 且大小写不统一（STRING / string 并存），转小写输出为 type。
                    # 已知取值 string/int/object/timestamp，未知值原样小写不丢信息；缺失保持空串，缺省渲染由前端定
                    "type": str(f.get("type") or f.get("storage_type") or "").strip().lower(),
                }
            )
    # 稳定排序：必填组 (0, 白名单次序) 在前，非必填组 (1, 0) 在后且保持接口原序
    required_order = {key: index for index, key in enumerate(BKSEC_REQUIRED_FIELD_KEYS)}
    fields.sort(key=lambda field: (0, required_order[field["key"]]) if field["required"] else (1, 0))
    return fields


def _normalize_risk_type(item: dict) -> dict:
    """
    归一化 BKSEC 风险类型列表项

    入参示例（来自 BKSEC risk_access_list API）：
    {
        "id": 159,
        "name": "云账号未启用MFA",
        "is_formal": True,
        "risk_access_fields": [...]
    }

    返回值示例：
    {
        "risk_type_id": "159",
        "risk_type_name": "云账号未启用MFA",
        "is_formal": True,
        "fields": [
            {"key": "submitter", "name": "提单人", "required": False, "type": "string"},
        ]
    }
    """
    if not isinstance(item, dict):
        return {}
    return {
        "risk_type_id": str(item.get("id", "")),
        "risk_type_name": item.get("name", "") or item.get("risk_type_name", ""),
        "is_formal": bool(item.get("is_formal", False)),
        "fields": _extract_risk_access_fields(item),
    }
