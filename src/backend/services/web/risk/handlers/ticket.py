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

import abc
import datetime
import json
import uuid
from typing import Any, List, Optional

from bk_resource import api, resource
from bk_resource.settings import bk_resource_settings
from blueapps.utils.logger import logger
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy
from rest_framework.settings import api_settings

from apps.itsm.constants import TicketStatus
from apps.itsm.utils import is_itsm_v4_enabled
from apps.meta.models import GlobalMetaConfig
from apps.meta.utils.saas import get_saas_url
from apps.notice.constants import CloseReason, EventType
from apps.notice.models import NoticeGroup
from apps.permission.handlers.actions import ActionEnum
from apps.sops.constants import SOPSTaskStatus
from core.exceptions import RiskStatusInvalid
from core.tenant import get_platform_operator
from services.web.risk.constants import (
    SECURITY_PERSON_KEY,
    ApproveTicketFields,
    BkSecPushStatus,
    ItsmVersion,
    RiskDisplayStatus,
    RiskLabel,
    RiskStatus,
    TicketNodeStatus,
)
from services.web.risk.exceptions import AutoProcessParamsError
from services.web.risk.handlers.risk import RiskHandler
from services.web.risk.handlers.rule import RiskRuleHandler
from services.web.risk.models import (
    ProcessApplication,
    Risk,
    RiskRule,
    TicketNode,
    UserType,
)
from services.web.risk.parser import RiskNoticeParser
from services.web.risk.utils import (
    SOP_STATUS_WRITE_CONFLICT,
    SOP_STATUS_WRITE_RETRY_GRACE,
    SOP_STATUS_WRITE_TERMINAL_KEEP,
    build_itsm_approve_callback_url,
    build_pa_constants,
    build_sops_task_callback_url,
    calc_task_duration,
    calc_task_start_timestamp,
    flush_pending_callback,
    is_user_input_constant,
    mark_callback_pending,
    resolve_sops_status_write_decision,
)
from services.web.risk.whitelist.constants import (
    WHITELIST_NODE_ACTION,
    WHITELIST_NODE_ACTION_LABEL,
)
from services.web.strategy_v2.constants import StrategyType
from services.web.strategy_v2.models import Strategy

# 流转历史去重窗口（秒）：窗口期内内容完全相同的重复写入视为同一次流转，不再重复落库
HISTORY_DEDUP_WINDOW_SEC = 5


def _is_condition_hide(constant: dict) -> bool:
    """模板用字符串 "true"/"false" 标记条件隐藏，布尔值同样认。"""
    flag = constant.get("is_condition_hide")
    if isinstance(flag, bool):
        return flag
    return isinstance(flag, str) and flag.strip().lower() == "true"


def _normalize_sops_constant_value(constant: dict, value: Any) -> Any:
    """按 BK-SOPS 变量协议转换常量值。

    人员选择器的原生值是逗号分隔字符串；其他结构化值保留历史 JSON 字符串行为。
    """

    if constant.get("custom_type") == "bk_user_selector" and isinstance(value, list):
        return ",".join(map(str, value))
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


def _is_blank_param_value(value: Any) -> bool:
    """None 和空白串算未填写。0 / False 是合法值。"""

    if value is None:
        return True
    return isinstance(value, str) and not value.strip()


def validate_auto_process_params(pa_id: int, pa_params: Any) -> None:
    """提交时（创建审批单或发起处理任务前）校验处理套餐必填参数。

    遍历标准运维模板的用户入参常量。可见必填变量必须有非空直接值，或非空字段引用；
    0 / False 保留。条件隐藏变量留给模板默认值，不参与校验。
    批量逐条调用时 pa_params 已是当前风险渲染后的结果，空插值会在这里被拒绝，
    避免审批套餐建成审批单并计为成功。
    """

    process_application = ProcessApplication.objects.filter(id=pa_id).first()
    if process_application is None:
        # 套餐不存在由调用方单独处理
        return
    template_info = api.bk_sops.get_template_info(
        template_id=process_application.sops_template_id, bk_biz_id=settings.DEFAULT_BK_BIZ_ID
    )
    pa_params = pa_params if isinstance(pa_params, dict) else {}
    missing_keys = []
    for c in template_info["pipeline_tree"]["constants"].values():
        if not is_user_input_constant(c):
            continue
        field = pa_params.get(c["key"])
        if not isinstance(field, dict):
            if _is_condition_hide(c):
                continue
            missing_keys.append(c["key"])
            continue
        # 条件隐藏变量保留模板默认值，空映射不视为缺参。
        if _is_condition_hide(c):
            continue
        field_name = field.get("field")
        if isinstance(field_name, str) and field_name.strip():
            continue
        if _is_blank_param_value(field.get("value")):
            missing_keys.append(c["key"])
    if missing_keys:
        raise AutoProcessParamsError(keys=",".join(missing_keys))


class RiskFlowBaseHandler:
    """
    用于流转风险单状态
    """

    name = gettext_lazy("默认流转")
    allowed_status = []
    # 自动流转 dispatcher 的匹配状态；与 allowed_status 分开，避免手动操作状态被自动调度。
    flow_statuses = ()

    @classmethod
    def match(cls, risk: Risk) -> bool:
        """当前 handler 是否可由自动流转 dispatcher 执行。"""

        return risk.status in cls.flow_statuses

    # 是否允许重复写入流转历史：纯留痕类动作（如风险处理经验）需要保留每一次记录
    allow_duplicate_history = False

    # 本次流转使用的 ITSM 版本：由建单类流转（如 ForApprove）在 process 中按部署开关确定后写入节点。
    # 为 None 时沿用模型默认版本，供后续状态查询/撤销按同一版本处理。
    itsm_version = None

    # 默认映射：status → display_status
    # 子类可覆盖以实现特殊映射（如 NewRisk 将 AWAIT_PROCESS 映射为"待处理"）
    DISPLAY_STATUS_MAP = {
        RiskStatus.NEW: RiskDisplayStatus.NEW,
        RiskStatus.PENDING_CONFIRM: RiskDisplayStatus.PENDING_CONFIRM,  # 二次确认状态
        RiskStatus.FOR_APPROVE: RiskDisplayStatus.FOR_APPROVE,
        RiskStatus.AUTO_PROCESS: RiskDisplayStatus.AUTO_PROCESS,
        RiskStatus.CLOSED: RiskDisplayStatus.CLOSED,
        RiskStatus.AWAIT_PROCESS: RiskDisplayStatus.PROCESSING,  # 默认"处理中"
    }

    def __init__(self, risk_id: str, operator: str, trigger_node_id: Optional[str] = None):
        self.risk: Risk = Risk.objects.get(risk_id=risk_id)
        self.operator = operator
        self.trigger_node_id = str(trigger_node_id or "")
        self.rule: RiskRule = None
        self.process_application: ProcessApplication = None
        self._sops_task_id = ""
        self._itsm_ticket_id = ""
        self._callback_token = ""
        self.init_rule()
        self.init_process_application()
        self.strategy: Strategy = Strategy.objects.filter(strategy_id=self.risk.strategy_id).first()
        # 本次流转结束后是否还需要由 dispatcher 触发下一个 handler。
        self.next_step_required = False
        # 关单原因（CloseReason 值），仅在 CloseRisk 路径由调用方显式传入
        self.close_reason = None
        # update_operator 清空 current_operator 前记录的处理人，供关单/误报通知使用
        self._notice_operators_before_clear: Optional[List[str]] = None

    def init_rule(self) -> None:
        if self.risk.rule_id:
            self.rule: RiskRule = RiskRule.objects.filter(
                rule_id=self.risk.rule_id, version=self.risk.rule_version
            ).first()
        else:
            self.rule: RiskRule = None

    def init_process_application(self, pa_id: str = None) -> None:
        if pa_id:
            self.process_application: ProcessApplication = ProcessApplication.objects.filter(id=pa_id).first()
        elif self.rule and self.rule.pa_id:
            self.process_application: ProcessApplication = ProcessApplication.objects.filter(id=self.rule.pa_id).first()
        else:
            self.process_application: ProcessApplication = None

    @classmethod
    def load_security_person(cls) -> List[str]:
        """
        获取安全接口人
        """

        return GlobalMetaConfig.get(config_key=SECURITY_PERSON_KEY)

    def load_processor(self) -> List[str]:
        """
        获取处理人(用安全接口人进行兜底)

        处理人来源
        规则策略
            1. 全局策略风险：分派规则 DispatchRule.processor
            2. 场景策略风险：命中发现规则的 StrategyRule.processor
        模型策略（strategy_type=model）：策略级 processor_groups
        """

        # 获取策略
        if not self.strategy:
            return self.load_security_person()

        # 1. 规则策略 全局策略风险：从分派规则中获取处理组
        if getattr(self.risk, "dispatch_rule_id", None):
            from services.web.strategy_v2.models import DispatchRule

            # 建单时已固化处理人快照：直接复用，分派规则后续编辑不影响已产生单据
            if self.risk.current_operator:
                return self.risk.current_operator

            dispatch_rule = DispatchRule._base_manager.filter(rule_id=self.risk.dispatch_rule_id).first()
            if dispatch_rule:
                processor_groups: List[NoticeGroup] = list(
                    NoticeGroup.objects.filter(group_id__in=dispatch_rule.processor or [])
                )
                parsed_members = RiskNoticeParser(risk=self.risk).parse_groups(processor_groups)
                if parsed_members:
                    return parsed_members
            return self.load_security_person()

        # 2. 规则策略 场景策略：从命中发现规则中获取处理组
        if self.strategy.strategy_type == StrategyType.RULE:
            from services.web.strategy_v2.models import StrategyRule

            group_ids = []
            if getattr(self.risk, "strategy_rule_id", None):
                rule = StrategyRule._base_manager.filter(rule_id=self.risk.strategy_rule_id).first()
                if rule:
                    group_ids = rule.processor or []
            if not group_ids:
                # 未关联规则（旧 SQL 未重建窗口期建的单据）时回退策略级处理组，
                group_ids = self.strategy.processor_groups or []
            processor_groups = list(NoticeGroup.objects.filter(group_id__in=group_ids))
            origin_members = NoticeGroup.parse_members(processor_groups)
            # 解析处理组
            parsed_members = RiskNoticeParser(risk=self.risk).parse_groups(processor_groups)
            logger.info(
                f"[{self.__class__.__name__}]Risk:{self.risk.risk_id};"
                f"Notice Groups Members:{origin_members};Parsed Members:{parsed_members}"
            )
            return parsed_members or self.load_security_person()

        # 3. 模型策略：策略级处理组
        processor_groups = list(NoticeGroup.objects.filter(group_id__in=self.strategy.processor_groups or []))
        origin_members = NoticeGroup.parse_members(processor_groups)
        # 解析处理组(变量)
        parsed_members = RiskNoticeParser(risk=self.risk).parse_groups(processor_groups)
        logger.info(
            f"[{self.__class__.__name__}]Risk:{self.risk.risk_id};"
            f"Notice Groups Members:{origin_members};Parsed Members:{parsed_members}"
        )
        return parsed_members or self.load_security_person()

    def load_last_operator(self) -> List[str]:
        """
        获取上一个人工处理节点的处理人
        仅适用于人工发起处理套餐的情况，因为人工发起处理套餐，在这之前一定会有人工处理节点并且动作为处理套餐
        需要处理审批失败和执行失败两种情况
        """

        nodes = TicketNode.objects.filter(risk_id=self.risk.risk_id, is_test=False).order_by("-timestamp")
        for node in nodes:
            if node.action == CustomProcess.__name__ and node.extra.get("custom_action") == AutoProcess.__name__:
                return [node.operator]
        return []

    @transaction.atomic()
    def run(self, *args, **kwargs) -> None:
        """
        处理风险单
        """

        # 行锁内取最新状态（锁持有至本事务提交）：与人工关单入口全程互斥（BKSEC 1578946 并发约束）。
        # 刷新后 pre_check 基于最新状态校验，已关单在流程动作/外部调用/写历史之前即被终止；
        # 人工关单若在流转事务提交后执行，撤销逻辑必能查到已提交的 RUNNING 节点。
        locked = Risk.objects.select_for_update().filter(risk_id=self.risk.risk_id).only("status").first()
        if locked is not None:
            self.risk.status = locked.status
        if self.trigger_node_id:
            current_history = self.risk.last_history
            if (
                current_history is None
                or getattr(current_history._state, "adding", True)
                or str(current_history.id) != self.trigger_node_id
            ):
                logger.info(
                    "[RiskFlow] skip stale trigger node risk_id=%s trigger_node_id=%s current_node_id=%s",
                    self.risk.risk_id,
                    self.trigger_node_id,
                    getattr(current_history, "id", None),
                )
                self.next_step_required = False
                return
        self.pre_check(*args, **kwargs)
        # 关单/误报会在 update_operator 清空 current_operator，先记录清空前的处理人供通知使用
        self._notice_operators_before_clear = list(self.risk.current_operator or [])
        process_result = self.process(*args, **kwargs)
        self.update_operator(process_result=process_result, *args, **kwargs)
        self.update_status(process_result=process_result, *args, **kwargs)
        self.sync_display_status()
        self.record_history(process_result=process_result, *args, **kwargs)
        self.sync_notice_lifecycle(*args, **kwargs)
        self.auth_current_operator()
        self.notice_current_operator()
        self.auth_notice_user()
        self.post_process(process_result=process_result, *args, **kwargs)
        self.next_step_required = self.has_next_flow_step()

    def has_next_flow_step(self) -> bool:
        """当前状态是否还能匹配到不同的自动流转 handler。"""

        return any(handler is not self.__class__ and handler.match(self.risk) for handler in AUTO_FLOW_HANDLERS)

    def resolve_display_status(self) -> Optional[str]:
        """
        解析展示状态。
        """
        return self.DISPLAY_STATUS_MAP.get(self.risk.status)

    def sync_display_status(self):
        """根据当前 status 自动同步 display_status"""
        display_status = self.resolve_display_status()
        if display_status and self.risk.display_status != display_status:
            self.risk.display_status = display_status
            self.risk.save(update_fields=["display_status"])

    def sync_notice_lifecycle(self, *args, **kwargs) -> None:
        """
        新链路生命周期钩子：首次进入待处理启动计时，关单/误报停止计时，并触发事件通知。

        统一走 A 的 emit_notice_event；通知异常只记录日志、不向上抛出，避免阻断风险流转事务。
        事件接收角色：
        - risk_process / close_misreport / package_failed：处理人 + 关注人（同渠道同人去重，处理人优先）；
        - confirm：仅确认人；
        - overdue / escalate：仅处理人 / 升级组。
        """
        from services.web.risk.deadline import start_deadline, stop_deadline
        from services.web.risk.notice_target import sync_processor_snapshot

        try:
            if self.risk.status == RiskStatus.AWAIT_PROCESS:
                # 状态 + 实例状态驱动：当前周期为 pending 且进入待处理即启动；已 active 时幂等跳过，
                # 因此转单（TransOperator）不会重置已有计时，重开（新 cycle_no）会启动新周期。
                start_deadline(self.risk)

            # 关单/误报/白名单/自动关单：停计时（不受渠道开关影响）
            if self.risk.status == RiskStatus.CLOSED:
                stop_deadline(self.risk.risk_id)

            # 通知的处理人上下文：仅清空 current_operator 的事件（关单/误报）使用清空前的处理人，
            # 其余事件使用更新后的 current_operator。
            notify_operators = self._resolve_notice_operators()

            # 处理人变更后同步处理人快照（基于原始成员模板 + 最新处理人重建）
            if sync_processor_snapshot(self.risk, operators=notify_operators):
                self.risk.save(update_fields=["notice_target_snapshot"])

            event_type = self.get_notice_event_type()
            if not event_type:
                return
            self._emit_notice_event(event_type)
        except Exception as err:  # NOCC:broad-except(通知失败不阻断风险流转)
            logger.exception("[NoticeLifecycle] risk_id=%s err=%s", self.risk.risk_id, err)

    def _emit_notice_event(self, event_type: str) -> None:
        """按事件类型构造批次并投递通知；异常不阻断主流程。"""
        from apps.notice.send_service import emit_notice_event
        from services.web.risk.deadline import get_current_cycle_no
        from services.web.risk.notice_target import build_notice_batches

        try:
            notify_operators = self._resolve_notice_operators()
            roles = self.get_notice_roles(event_type)
            batches = build_notice_batches(self.risk, roles, operators=notify_operators, scene_id=self.risk.scene_id)
            if not batches:
                return
            emit_notice_event(
                event_type=event_type,
                risk_id=self.risk.risk_id,
                scene_id=self.risk.scene_id or 0,
                cycle_no=get_current_cycle_no(self.risk.risk_id),
                batches=batches,
                source_id=self.get_notice_source_id(),
            )
        except Exception as err:  # NOCC:broad-except(通知失败不阻断风险流转)
            logger.exception(
                "[NoticeLifecycle] emit failed risk_id=%s event_type=%s err=%s", self.risk.risk_id, event_type, err
            )

    def _resolve_notice_operators(self) -> List[str]:
        """
        解析本次事件使用的处理人上下文。

        - 清空 current_operator 的事件（CloseRisk/MisReport/ConfirmAsMisReport）使用更新前处理人；
        - 其余事件（NewRisk/TransOperator/ReOpen/ForApprove/AutoProcess/OperateFailed）使用更新后处理人；
        - CustomProcess 等未变更处理人的事件沿用当前 current_operator。
        """
        name = self.__class__.__name__
        if name in ("CloseRisk", "MisReport", "ConfirmAsMisReport"):
            return list(getattr(self, "_notice_operators_before_clear", None) or [])
        return list(self.risk.current_operator or [])

    def get_notice_roles(self, event_type: str) -> List[str]:
        """按事件类型返回接收角色（有序：处理人在前，同渠道同人优先处理人）。"""
        if event_type == EventType.CONFIRM.value:
            return ["confirmer"]
        if event_type in (EventType.OVERDUE.value, EventType.ESCALATE.value):
            return ["processor"]
        return ["processor", "follower"]

    def get_notice_event_type(self) -> Optional[str]:
        """按 handler 类别映射业务事件类型；无对应事件返回 None。

        落点门控：处理类事件（risk_process）的语义是"风险需要人处理"，
        仅在本次流转实际落点为待处理时发送。套餐轮询/审批轮询等状态刷新流转
        （update_status 幂等回写当前状态）同样适用，避免处理中/审批中的单重复提醒。
        """
        name = self.__class__.__name__
        if name in ("NewRisk", "ReOpen", "ReOpenMisReport", "TransOperator"):
            if name in ("NewRisk", "ReOpenMisReport") and not self._enters_await_process():
                # 有处理套餐：NewRisk 流向审批中/自动处理，无人工处理动作，不发风险处理通知；
                # 由 AutoProcess/ForApprove 在实际转待处理（失败/拒绝）时补发。
                return None
            return EventType.RISK_PROCESS.value
        if name in ("ForApprove", "OperateFailed"):
            # 审批拒绝或流转异常落点待处理，补发风险处理通知；审批轮询中不发。
            # 套餐失败/成功不自动关单的待处理通知由 AutoProcess.post_process 在 package_failed 后发出。
            # 落点待处理后同一节点被重复推进的幂等风险由 risk_process 幂等键（含本次节点 ID）兜底。
            if not self._enters_await_process():
                return None
            return EventType.RISK_PROCESS.value
        if name in ("CloseRisk", "MisReport", "ConfirmAsMisReport"):
            # 仅 manual_close / misreport 发通知；auto_close / whitelist_close 只停计时
            if self.close_reason not in CloseReason.need_notice():
                return None
            return EventType.CLOSE_MISREPORT.value
        return None

    def _enters_await_process(self) -> bool:
        """本次流转（update_status 后）风险是否处于待处理状态。"""

        return self.risk.status == RiskStatus.AWAIT_PROCESS

    def get_notice_source_id(self) -> Optional[str]:
        """risk_process / package_failed 的幂等来源：本次流转节点 ID。

        幂等键按事件类型分桶（见 send_service._build_emit_dedup_key），同一 cycle 内
        建单提醒与套餐失败/审批拒绝的落点补发来源不同，互不吞没；其余事件类型不消费该值。
        """
        last = self.risk.last_history
        return str(last.id) if last else None

    def pre_check(self, *args, **kwargs) -> None:
        """
        预检查
        """

        # 已关闭状态
        if self.risk.status == RiskStatus.CLOSED:
            raise RiskStatusInvalid(message=RiskStatusInvalid.MESSAGE % self.risk.status)

        # 待确认状态禁止所有普通操作（仅 ConfirmRisk 和 ConfirmAsMisReport 允许）
        if self.risk.status == RiskStatus.PENDING_CONFIRM:
            raise RiskStatusInvalid(message="待确认状态不能执行此操作")

        # 状态不在允许的范围内
        if self.allowed_status and self.risk.status not in self.allowed_status:
            raise RiskStatusInvalid(message=RiskStatusInvalid.MESSAGE % self.risk.status)

    @abc.abstractmethod
    def process(self, *args, **kwargs) -> dict:
        """
        处理风险逻辑
        """

        raise NotImplementedError()

    @abc.abstractmethod
    def update_status(self, process_result: dict, *args, **kwargs) -> None:
        """
        更新风险状态
        """

        raise NotImplementedError()

    @abc.abstractmethod
    def update_operator(self, process_result: dict, *args, **kwargs) -> None:
        """
        更新处理人
        """

        raise NotImplementedError()

    def record_history(self, process_result: dict, *args, **kwargs) -> None:
        """
        记录流转历史
        """

        # 记录本次流转使用的 ITSM 版本：已有工单后续按该版本查询/撤销
        fields = {}
        if self.itsm_version:
            fields["itsm_version"] = self.itsm_version
        if self._sops_task_id:
            fields["sops_task_id"] = self._sops_task_id
        if self._itsm_ticket_id:
            fields["itsm_ticket_id"] = self._itsm_ticket_id
        if self._callback_token:
            fields["callback_token"] = self._callback_token
        self._create_history_node(
            process_result, self.build_history(process_result=process_result, *args, **kwargs), **fields
        )
        self.risk.save(update_fields=["last_operate_time"])

    def _create_history_node(self, process_result: dict, extra: dict, **fields) -> Optional[TicketNode]:
        """写入一条流转历史节点

        幂等兜底：同一次流转被重复写入会产出两条内容完全相同的节点（执行记录/流转历史出现重复数据），
        故在写入层判断——同一风险单、同一动作在窗口期内已存在 process_result 与 extra 均相同的节点时跳过。
        所有写入流转历史的地方都应走这里，避免直接 TicketNode.objects.create；
        fields 用于补充额外落库字段（如 itsm_version）。
        """

        if not self.allow_duplicate_history and self._has_same_history(process_result, extra):
            logger.warning(
                f"[RecordHistory] Skip duplicated node, risk_id={self.risk.risk_id}, action={self.__class__.__name__}"
            )
            return None
        action = self.__class__.__name__
        create_params = {
            "risk_id": self.risk.risk_id,
            "operator": self.operator,
            "current_operator": self.risk.current_operator,
            "action": action,
            "timestamp": datetime.datetime.now().timestamp(),
            "time": datetime.datetime.now().strftime(api_settings.DATETIME_FORMAT),
            "process_result": process_result,
            "duration": process_result.get("duration"),
            "pa_id": process_result.get("pa_id"),
            "extra": extra,
            "last_synced_at": timezone.now(),
        }
        if action == AutoProcess.__name__:
            create_params["sops_start_time"] = (
                calc_task_start_timestamp(process_result.get("status") or {}) or create_params["timestamp"]
            )
        create_params.update(fields)
        node = TicketNode.objects.create(**create_params)
        token = create_params.get("callback_token") or ""
        if token:
            source = "sops" if action == AutoProcess.__name__ else "itsm"
            transaction.on_commit(lambda token=token, source=source: flush_pending_callback(token, source=source))
        return node

    def _has_same_history(self, process_result: dict, extra: dict) -> bool:
        """窗口期内是否已存在内容完全相同的流转节点"""

        latest = (
            TicketNode.objects.filter(risk_id=self.risk.risk_id, action=self.__class__.__name__)
            .order_by("-timestamp")
            .first()
        )
        if latest is None:
            return False
        if datetime.datetime.now().timestamp() - (latest.timestamp or 0) > HISTORY_DEDUP_WINDOW_SEC:
            return False
        return (latest.process_result or {}) == (process_result or {}) and (latest.extra or {}) == (extra or {})

    def build_history(self, process_result: dict, *args, **kwargs) -> dict:
        """
        构造历史内容
        """

        return {}

    def record_create_node(self) -> None:
        """
        补写"风险产生"节点（after_confirm 分派建单时未写该节点）。

        直接复用 NewRisk 的 record_history，使该节点与 direct 流程写出的完全同构
        （action=NewRisk、extra={}）。幂等，已存在则跳过。
        在确认流程的事务内、于"风险确认/误报确认"节点之前调用，
        以保证时间戳天然递增，前端展示顺序正确（无需回拨时间戳）。
        """

        if TicketNode.objects.filter(risk_id=self.risk.risk_id, action=NewRisk.__name__).exists():
            return
        NewRisk(risk_id=self.risk.risk_id, operator=self.operator).record_history({})

    def post_process(self, process_result: dict, *args, **kwargs) -> None:
        """
        处理结束后执行
        """

        pass

    def auth_current_operator(self) -> None:
        """
        向当前责任人授权
        """

        if not self.risk.current_operator or not isinstance(self.risk.current_operator, list):
            return

        self.risk.auth_users(
            action=ActionEnum.LIST_RISK.id, users=self.risk.current_operator, user_type=UserType.OPERATOR
        )

    def auth_notice_user(self) -> None:
        """
        向关注人授权
        """

        if not self.risk.notice_users or not isinstance(self.risk.notice_users, list):
            return

        self.risk.auth_users(
            action=ActionEnum.LIST_RISK.id, users=self.risk.notice_users, user_type=UserType.NOTICE_USER
        )

    def notice_current_operator(self) -> None:
        """
        通知当前责任人

        DEPRECATED: 旧链路（Apps Notice 聚合发送）已停用。处理人通知改由新链路
        sync_notice_lifecycle 的 emit_notice_event(risk_process) 发送；
        保留空实现仅供旧测试/调用方兼容，不再写入旧链路日志。
        """
        logger.debug("[NoticeCurrentOperatorSkipped] legacy notice disabled, risk_id=%s", self.risk.risk_id)


def _skip_status_update_if_closed(risk_id: str, flow: str) -> bool:
    """行锁复检风险单是否已在流转期间被人工关闭。

    关单后状态机不再驱动（process_one_risk 对 CLOSED 不分派），但在途的
    审批/套餐流转仍可能执行到状态回写；此时跳过写回，避免已关单被拉回处理中（BKSEC 1578946）。
    select_for_update 与人工关单入口的行锁互斥，保证读到的是对方事务提交后的最终状态。
    """
    locked = Risk.objects.select_for_update().filter(risk_id=risk_id).only("status").first()
    if locked is not None and locked.status == RiskStatus.CLOSED:
        logger.warning("[%s] risk closed during flow, skip status update, risk_id=%s", flow, risk_id)
        return True
    return False


class NewRisk(RiskFlowBaseHandler):
    """
    新风险
    """

    name = gettext_lazy("流转新风险")
    allowed_status = [RiskStatus.NEW, RiskStatus.CLOSED]
    flow_statuses = (RiskStatus.NEW,)
    DISPLAY_STATUS_MAP = {
        **RiskFlowBaseHandler.DISPLAY_STATUS_MAP,
        RiskStatus.AWAIT_PROCESS: RiskDisplayStatus.AWAIT_PROCESS,  # 覆盖为"待处理"
    }

    def record_history(self, process_result: dict, *args, **kwargs) -> None:
        # 默认由本方法写出"风险产生"节点（direct 建单路径依赖此行为）。
        # 仅当确认流程已通过 record_create_node() 先行写入该节点时，
        # 由调用方传入 skip_record=True 避免重复记录。
        if kwargs.get("skip_record"):
            return
        super().record_history(process_result=process_result, *args, **kwargs)

    def pre_check(self, *args, **kwargs) -> None:
        if (
            self.risk.status == RiskStatus.CLOSED
            and self.risk.risk_label != RiskLabel.MISREPORT
            or self.risk.status not in self.allowed_status
        ):
            raise RiskStatusInvalid(message=RiskStatusInvalid.MESSAGE % self.risk.status)

    def process(self, *args, **kwargs) -> dict:
        # 初始化参数
        self.risk.origin_operator = []
        # 分派风险建单时已固化处理人快照（_apply_dispatch），流转时保留，由 update_operator 复用
        if not getattr(self.risk, "dispatch_rule_id", None):
            self.risk.current_operator = []
        self.risk.save(update_fields=["origin_operator", "current_operator"])
        # 只有有责任人时走规则；系统自动规则例外（如策略 BKSEC 发单）：
        # 自动派单不依赖责任人，无责任人也走规则，发单责任人兜底为安全接口人
        if self.risk.operator or self._has_enabled_auto_rule():
            # 初始化处理规则
            self.match_risk_rule()
            # 重新初始化
            self.init_rule()
            self.init_process_application()
        # 范围记录内容
        return {"rule_id": self.risk.rule_id, "rule_version": self.risk.rule_version}

    def update_operator(self, process_result: dict, *args, **kwargs) -> None:
        # 有处理套餐则当前处理人为空，否则为安全责任人
        self.risk.current_operator = [] if self.process_application and self.risk.operator else self.load_processor()
        self.risk.save(update_fields=["current_operator"])

    def _has_enabled_auto_rule(self) -> bool:
        """策略是否存在启用的系统自动规则（auto_strategy_id 非空）：自动派单不依赖责任人，无责任人也走规则匹配。

        按最新版本判定——启停只作用于最新版本，历史版本的 is_enabled 不代表当前状态。
        """
        return RiskRule.load_latest_rules().filter(auto_strategy_id=self.risk.strategy_id, is_enabled=True).exists()

    def match_risk_rule(self) -> None:
        RiskRuleHandler(risk_id=self.risk.risk_id).bind_rule()
        self.risk.refresh_from_db()

    def update_status(self, process_result: dict, *args, **kwargs) -> None:
        # 处理套餐
        if self.process_application:
            if self.process_application.need_approve:
                self.risk.status = RiskStatus.FOR_APPROVE
            else:
                self.risk.status = RiskStatus.AUTO_PROCESS
        # 人工处理
        else:
            self.risk.status = RiskStatus.AWAIT_PROCESS
        self.risk.save(update_fields=["status"])


class CloseRisk(RiskFlowBaseHandler):
    """
    手动关单
    """

    name = gettext_lazy("关单")

    def pre_check(self, *args, **kwargs) -> None:

        if self.risk.status == RiskStatus.PENDING_CONFIRM:
            raise RiskStatusInvalid(message="待确认状态不能执行关单操作")
        return

    def process(self, description: str, *args, **kwargs) -> dict:
        # 关单即终止：风险单不再跟进时撤销仍在执行的自动派单任务。
        # BKSEC 一直不回拨时回调/轮询节点会长期挂起、任务永不结束，关单是唯一的兜底终止时机。
        self._revoke_running_auto_process()
        return {}

    def _revoke_running_auto_process(self) -> None:
        """
        撤销本风险单仍在执行的自动派单任务

        复用强制终止能力：它内部先查 SOPS 任务状态，已结束的只回写节点状态、不会误撤销，
        因此"任务成功后自动关单"这条路径走过来也只是顺带把节点状态同步为已结束。

        撤销失败只记日志：关单不应被撤销失败阻断。
        """

        nodes = TicketNode.objects.filter(
            risk_id=self.risk.risk_id,
            action=AutoProcess.__name__,
            status=TicketNodeStatus.RUNNING,
            is_test=False,
        )
        for node in nodes:
            try:
                resource.risk.force_revoke_auto_process(risk_id=self.risk.risk_id, node_id=node.id)
            except Exception as err:  # NOCC:broad-except(撤销失败不得阻断关单)
                logger.exception(
                    "[CloseRisk] revoke auto process failed, risk_id=%s node_id=%s err=%s",
                    self.risk.risk_id,
                    node.id,
                    err,
                )

    def update_operator(self, process_result: dict, *args, **kwargs) -> None:
        self.risk.current_operator = []
        self.risk.save(update_fields=["current_operator"])

    def update_status(self, process_result: dict, *args, **kwargs) -> None:
        self.risk.status = RiskStatus.CLOSED
        self.risk.save(update_fields=["status"])

    def build_history(self, process_result: dict, *args, **kwargs) -> dict:
        return kwargs


class ForApprove(RiskFlowBaseHandler):
    """
    审批中
    """

    name = gettext_lazy("自动处理审批")
    allowed_status = [RiskStatus.FOR_APPROVE, RiskStatus.NEW, RiskStatus.AWAIT_PROCESS]
    flow_statuses = (RiskStatus.FOR_APPROVE,)

    def _build_approve_form_data(self, ticket_info: dict) -> dict:
        """构造发起审批单据所需的 form_data。"""

        # 预计算特殊字段值（按 bare_key 索引）
        special_values = {
            ApproveTicketFields.TITLE.key: gettext("【审计中心】执行%s审批") % self.process_application.name,
            ApproveTicketFields.PROCESS_APPLICATION_NAME_FIELD.key: self.process_application.name,
            ApproveTicketFields.TAGS.key: ";".join(self.risk.get_tag_names()),
            ApproveTicketFields.OPERATOR.key: ";".join(self.risk.operator),
            ApproveTicketFields.RISK_URL.key: "{}/risk-manage/detail/{}".format(
                get_saas_url(settings.APP_CODE), self.risk.risk_id
            ),
        }

        form_data = {}
        for field in ticket_info["fields"]:
            key = field["key"]
            # V4 表单字段 key 带 ticket__ 命名空间前缀，统一去前缀后比对
            bare_key = key.split("__", 1)[-1]
            if bare_key in special_values:
                value = special_values[bare_key]
            else:
                value = (
                    self.process_application.approve_config.get(key, {}).get("value")
                    or self.process_application.approve_config.get(bare_key, {}).get("value")
                    or getattr(self.risk, bare_key, "")
                )
                if isinstance(value, (dict, list)):
                    value = json.dumps(value, ensure_ascii=False)
            form_data[key] = value
        return form_data

    def _build_approve_options(self, ticket_info: dict) -> dict:
        """构造发起审批单据所需的 options。

        仅针对带有选项（下拉框、单选、多选等）的字段，将模板字段 choices 转为
        ITSM V4 options 协议（[{key, name, parent}]），供表单回显与选项校验使用。
        无选项的字段（choice 为空列表）不纳入。
        """

        options = {}
        for field in ticket_info["fields"]:
            choice = field.get("choice") or []
            if not choice:
                continue
            options[field["key"]] = [{"key": item["key"], "name": item["name"], "parent": None} for item in choice]
        return options

    def process(self, pa_config: dict = None, **kwargs) -> dict:
        """
        三种发起方式
        1. 规则发起审批
        2. 人工选择处理套餐
        3. 自动更新审批状态
        """

        itsm_version = self.risk.last_history.itsm_version

        # 已发起则获取单据状态（V4 按工单 ID 查询，V3 按 sn 查询；ticket_detail 各版本通用）
        if itsm_version == ItsmVersion.V4:
            ticket_id = self.load_approve_ticket_id()
            if ticket_id:
                stored_status = self._load_stored_terminal_status()
                if stored_status is not None:
                    return {"status": stored_status}
                return {"status": get_itsm_ticket_status(ticket_id)}
        elif itsm_version == ItsmVersion.V3:
            sn = self.load_approve_sn()
            if sn:
                stored_status = self._load_stored_terminal_status()
                if stored_status is not None:
                    return {"status": stored_status}
                return {"status": api.bk_itsm.ticket_approve_result(sn=[sn])[0]}

        # 手动传入处理套餐需要重新初始化处理套餐
        if pa_config:
            self.init_process_application(pa_config["pa_id"])

        # 未发起则发起单据：按部署级开关选择版本
        # - 已启用 ITSM V4（迁移后）=> 无单据的风险单统一用 V4 创建；
        # - 未升级 ITSM V4 的部署环境 => 保留 V3 接口契约（approve_service_id 仍是 V3 服务 ID）。
        if is_itsm_v4_enabled():
            return self._create_v4_ticket()
        return self._create_v3_ticket()

    def _create_v4_ticket(self) -> dict:
        """按 ITSM V4 创建审批单据（approve_service_id 为 workflow_key）。"""

        self.itsm_version = ItsmVersion.V4
        ticket_info = resource.itsm.get_service_detail(
            id=self.process_application.approve_service_id, version=ItsmVersion.V4
        )
        form_data = self._build_approve_form_data(ticket_info)
        options = self._build_approve_options(ticket_info)

        create_kwargs = {
            "operator": get_platform_operator(),
            "workflow_key": self.process_application.approve_service_id,
            "form_data": form_data,
            "options": options,
            "is_submit": True,
        }
        if settings.BKAUDIT_CALLBACK_URL_PREFIX:
            callback_token = uuid.uuid4().hex
            mark_callback_pending(callback_token)
            create_kwargs["callback_url"] = build_itsm_approve_callback_url()
            create_kwargs["callback_token"] = callback_token
            self._callback_token = callback_token
        ticket = api.bk_itsm_v4.ticket_create(**create_kwargs)
        self._itsm_ticket_id = str(ticket.get("id") or "")
        status = get_itsm_ticket_status(ticket["id"])
        return {"ticket": ticket, "status": status}

    def _create_v3_ticket(self) -> dict:
        """按 ITSM V3 创建审批单据（approve_service_id 为 V3 服务 ID）。"""

        self.itsm_version = ItsmVersion.V3
        ticket_info = resource.itsm.get_service_detail(
            id=self.process_application.approve_service_id, version=ItsmVersion.V3
        )
        form_data = self._build_approve_form_data(ticket_info)
        fields = []
        for field in ticket_info["fields"]:
            field["value"] = form_data.get(field["key"], "")
            fields.append(field)

        ticket = api.bk_itsm.create_ticket(
            service_id=self.process_application.approve_service_id,
            creator=bk_resource_settings.PLATFORM_AUTH_ACCESS_USERNAME,
            fields=fields,
        )
        status = api.bk_itsm.ticket_approve_result(sn=[ticket["sn"]])[0]
        return {"ticket": ticket, "status": status}

    @staticmethod
    def _parse_workflow_fields(workflow_detail: dict) -> dict:
        """
        将 V4 Workflows 接口返回的单个流程（workflow dict）解析为字段列表。

        workflow dict 来自 workflows().items[0]，其表单字段定义位于
        form_canvas_data.jsonschema.properties（key 形如 ticket__title）。
        """

        form_canvas_data = workflow_detail.get("form_canvas_data") or {}
        jsonschema = form_canvas_data.get("jsonschema") or {}
        properties = jsonschema.get("properties") or {}
        fields = []
        for key, prop in properties.items():
            fields.append(
                {
                    "key": key,
                    "name": prop.get("title", ""),
                    "type": prop.get("type", "STRING").upper(),
                }
            )
        return {"fields": fields}

    def update_operator(self, process_result: dict, **kwargs) -> None:
        status = process_result.get("status", {})
        current_status = status.get("current_status")
        approve_result = status.get("approve_result")
        # 审批不通过，单据异常，转给节点处理人或安全责任人
        if (current_status in TicketStatus.get_success_status() and not approve_result) or (
            current_status in TicketStatus.get_failed_status()
        ):
            self.risk.current_operator = self.load_last_operator() or self.load_processor()
        # 其他情况处理人为空
        else:
            self.risk.current_operator = []
        self.risk.save(update_fields=["current_operator"])

    def load_approve_ticket_id(self) -> str:
        """
        取单据 id 作为「是否已发起」的判断依据。
        """

        return str(self.risk.last_history.process_result.get("ticket", {}).get("id") or "")

    def load_approve_sn(self) -> str:
        """
        工单编号。V4 不再按 sn 查询，仅用于识别 V3 遗留的历史在途单据（无 V4 工单 ID）。
        """

        return self.risk.last_history.process_result.get("ticket", {}).get("sn", "") or ""

    def _load_stored_terminal_status(self) -> Optional[dict]:
        """节点已由回调/同步写入终态时直接复用，避免链式推进再次回源 ITSM。"""

        node = self.risk.last_history
        if node is None or node.action != ForApprove.__name__ or node.status != TicketNodeStatus.FINISHED:
            return None
        status = (node.process_result or {}).get("status") or {}
        if status.get("current_status") in TicketStatus.get_finished_status():
            return status
        return None

    def update_status(self, process_result: dict, **kwargs) -> None:
        # 审批状态回写前复查：期间被人工关闭则跳过（BKSEC 1578946 并发一致性）
        if _skip_status_update_if_closed(self.risk.risk_id, self.__class__.__name__):
            return
        status = process_result.get("status", {})
        current_status = status.get("current_status")
        approve_result = status.get("approve_result")
        # 不通过 或 单据状态异常
        if (current_status in TicketStatus.get_failed_status()) or (
            current_status in TicketStatus.get_success_status() and not approve_result
        ):
            self.risk.status = RiskStatus.AWAIT_PROCESS
        # 通过
        elif current_status in TicketStatus.get_success_status() and approve_result:
            self.risk.status = RiskStatus.AUTO_PROCESS
        # 其他情况保留为审批中
        else:
            self.risk.status = RiskStatus.FOR_APPROVE
        self.risk.save(update_fields=["status"])

    def record_history(self, process_result: dict, **kwargs) -> None:
        # 首次发起需要记录
        if process_result.get("ticket"):
            return super().record_history(process_result, **kwargs)
        # 已有单据且状态不同则更新状态
        if "status" in process_result:
            history_status = self.risk.last_history.process_result.get("status") or {}
            current_status = process_result.get("status") or {}
            if current_status.get("current_status") != history_status.get("current_status"):
                self.risk.last_history.process_result.update(process_result)
                self.risk.last_history.last_synced_at = timezone.now()
                self.risk.last_history.save(update_fields=["process_result", "last_synced_at"])

    def build_history(self, process_result: dict, *args, **kwargs) -> dict:
        return kwargs


# V4 ITSM 工单状态标识（小写）与旧 ITSM TicketStatus（大写）的映射
ITSM_V4_STATUS_MAPPING = {
    "running": TicketStatus.RUNNING.value,
    "finished": TicketStatus.FINISHED.value,
    "termination": TicketStatus.TERMINATED.value,
    "failed": TicketStatus.FAILED.value,
    "revoked": TicketStatus.REVOKED.value,
    "suspend": TicketStatus.SUSPEND.value,
    "receiving": TicketStatus.RECEIVING.value,
    "distributing": TicketStatus.DISTRIBUTING.value,
    "wait": TicketStatus.WAIT.value,
}


def extract_current_processor(detail: dict) -> str:
    """
    从 V4 工单详情里取当前处理人
    """

    for item in detail.get("current_processors") or []:
        if not isinstance(item, dict) or item.get("processor_type") != "user":
            continue
        processor = item.get("processor")
        if isinstance(processor, (list, tuple)):
            return ";".join(str(p) for p in processor)
        return str(processor or "")
    return ""


def get_itsm_ticket_status(ticket_id: str) -> dict:
    """
    通过 ITSM V4 的 ticket_detail 接口获取工单审批状态。

    返回结构与 V3 的 ticket_approve_result 对齐（id/title/update_at/ticket_url/
    updated_by/approve_result/current_status），避免下游 sync_auto_result 与前端
    节点展示因字段缺失取不到值。
    """

    detail = api.bk_itsm_v4.ticket_detail(id=ticket_id)
    current_status = ITSM_V4_STATUS_MAPPING.get((detail.get("status") or "").lower())
    if not current_status:
        logger.warning("unmapped V4 itsm status: %s", detail.get("status"))
        current_status = detail.get("status")
    return {
        "id": detail.get("id"),
        "sn": detail.get("sn"),
        "title": detail.get("title") or "",
        "update_at": detail.get("updated_at") or "",
        "ticket_url": detail.get("frontend_url") or "",
        "updated_by": extract_current_processor(detail),
        "approve_result": detail.get("approve_result"),
        "current_status": current_status,
    }


class AutoProcess(RiskFlowBaseHandler):
    """
    自动套餐处理
    """

    name = gettext_lazy("自动套餐处理")
    allowed_status = [RiskStatus.AUTO_PROCESS, RiskStatus.FOR_APPROVE, RiskStatus.AWAIT_PROCESS]
    flow_statuses = (RiskStatus.AUTO_PROCESS,)

    def process(self, pa_config: dict = None, **kwargs) -> dict:
        """
        三种发起方式
        1. 审批通过
        2. 人工选择处理套餐
        3. 自动更新审批状态
        """

        # 人工显式选择，或最后一条是带本次套餐配置的审批节点时，不复用更早的任务。
        # 自动轮询两者都没有，才刷新已有任务，避免最后一条记录被顶掉后重复建单。
        explicit_pa_config = pa_config
        approval_pa_config = None if explicit_pa_config else self._pa_config_from_latest_approval()
        self._reused_task_node = None
        if explicit_pa_config is None and approval_pa_config is None:
            reused = self._refresh_existing_task()
            if reused is not None:
                return reused

        # 触发方式快照：人工选择(显式传参) / 审批通过(上个节点为审批) / 规则自动匹配
        last_node = self.risk.last_history
        trigger = (
            "manual"
            if explicit_pa_config
            else ("approve" if last_node and last_node.action == ForApprove.__name__ else "auto")
        )
        # 显式传参优先；否则用刚通过的审批节点配置
        if explicit_pa_config:
            pa_config = explicit_pa_config
        elif approval_pa_config:
            pa_config = approval_pa_config
        elif last_node and last_node.action == ForApprove.__name__:
            pa_config = (last_node.extra or {}).get("pa_config")
        # 配置有处理套餐则重新初始化处理套餐
        pa_id, pa_params = None, None
        if pa_config:
            pa_id, pa_params = pa_config["pa_id"], pa_config["pa_params"]
            self.init_process_application(pa_id=pa_id)
        # 构造任务参数
        template_info = api.bk_sops.get_template_info(
            template_id=self.process_application.sops_template_id, bk_biz_id=settings.DEFAULT_BK_BIZ_ID
        )
        pa_params = pa_params if pa_params is not None else (self.rule.pa_params if self.rule else {})
        if not isinstance(pa_params, dict):
            pa_params = {}
        # BKSEC 规则/手动发单：pa_params 存的是模板，派单时按当前风险渲染成终值。
        # 渲染上下文只组装一次（load_risk_events 为外部查询，不可按字段重复触发）
        # 自动规则、内置套餐或手动标志都触发 BKSEC 渲染（内置套餐可持久恢复）。
        is_bksec_auto_rule = (
            bool(getattr(self.rule, "auto_strategy_id", None))
            or bool(getattr(self.process_application, "is_builtin", False))
            or bool((pa_config or {}).get("bksec_manual"))
        )
        # 内部标志不写入流转历史 extra
        if isinstance(pa_config, dict):
            pa_config.pop("bksec_manual", None)
        bksec_context = None
        if is_bksec_auto_rule:
            from services.web.risk.bksec.render import build_render_context

            bksec_context = build_render_context(risk=self.risk)
        constants = {}
        missing_keys = []
        for c in template_info["pipeline_tree"]["constants"].values():
            # 只覆盖用户入参。节点输出和隐藏变量传值会覆盖模板绑定，交给标准运维运行时处理。
            if not is_user_input_constant(c):
                continue
            field = pa_params.get(c["key"])
            if not isinstance(field, dict):
                # 条件字段未渲染时前端不会提交 key，此时保留标准运维模板默认值。
                if _is_condition_hide(c):
                    continue
                missing_keys.append(c["key"])
                continue
            # 前端保证字段映射和直接输入互斥；取值后统一在调用边界适配 BK-SOPS 协议。
            field_name = field.get("field")
            value = getattr(self.risk, field_name, "") if field_name else field.get("value", "")
            # 责任人为空时兜底安全接口人。
            if field_name == "operator" and not value:
                value = [person for person in (self.load_security_person() or []) if person]
            # BKSEC 自动规则：pa_params 存的是模板，派单时按当前风险加工成终值
            if is_bksec_auto_rule:
                from services.web.risk.bksec.contract import render_bksec_constant

                value = render_bksec_constant(c["key"], value, bksec_context, self.risk)
            value = _normalize_sops_constant_value(c, value)
            if isinstance(value, datetime.datetime):
                value = value.astimezone(tz=timezone.get_default_timezone()).strftime(api_settings.DATETIME_FORMAT)
            constants[c["key"]] = value
        if missing_keys:
            raise AutoProcessParamsError(keys=",".join(missing_keys))
        # 入参快照（key/name/value）：执行记录详情据此展示"当时真正发出去的套餐入参"
        pa_constants = build_pa_constants(template_info["pipeline_tree"]["constants"], constants)
        params = {
            "name": f"{self.process_application.name}_{int(datetime.datetime.now().timestamp() * 1000)}",
            "constants": constants,
            "bk_biz_id": settings.DEFAULT_BK_BIZ_ID,
            "template_id": self.process_application.sops_template_id,
        }
        if settings.BKAUDIT_CALLBACK_URL_PREFIX:
            callback_token = uuid.uuid4().hex
            mark_callback_pending(callback_token)
            params["callback_url"] = build_sops_task_callback_url(callback_token)
            params["callback_version"] = "v2"
            self._callback_token = callback_token
        # 没有任务创建任务
        result = api.bk_sops.create_task(**params)
        self._sops_task_id = str(result.get("task_id") or "")
        api.bk_sops.start_task(task_id=result["task_id"], bk_biz_id=settings.DEFAULT_BK_BIZ_ID)
        try:
            task_status = api.bk_sops.get_task_status(task_id=result["task_id"], bk_biz_id=settings.DEFAULT_BK_BIZ_ID)
        except Exception:  # NOCC:broad-except(状态查询失败不能丢掉已创建的任务关联)
            # create/start 已成功，远端任务可能已经在执行；这里只回退为乐观 RUNNING，
            # 保证执行记录和 task_id 落库，后续 sync_auto_result 会再刷新真实状态。
            logger.exception(
                "[AutoProcess] get_task_status failed, keep task_id=%s risk_id=%s",
                result.get("task_id"),
                self.risk.risk_id,
            )
            task_status = {"state": SOPSTaskStatus.RUNNING.value}
        process_result = {
            "task": result,
            "status": task_status,
            # 套餐/任务快照：执行记录据此展示（历史节点无快照时由记录接口走规则链路兜底）
            "pa_id": self.process_application.id,
            "pa_name": self.process_application.name,
            "task_name": params["name"],
            "trigger": trigger,
            # 套餐入参快照：后续状态刷新是原地 update 合并，该键不会被冲掉
            "pa_constants": pa_constants,
        }
        return self._attach_failure_hint(process_result, task_id=str(result.get("task_id") or ""))

    def _attach_failure_hint(self, process_result: dict, task_id: str = "") -> dict:
        """写入点落失败提示（非失败状态原样返回）"""
        status = process_result.get("status") or {}
        if status.get("state") in SOPSTaskStatus.get_failed_status():
            from services.web.risk.utils import fill_failure_info

            process_result["failure_hint"] = fill_failure_info(status, task_id=task_id)
        # 冗余存储 duration（秒），用于排序
        process_result["duration"] = calc_task_duration(status)
        return process_result

    def update_operator(self, process_result: dict, *args, **kwargs) -> None:
        auto_close_risk = self.get_auto_close_risk(pa_config=kwargs.get("pa_config"))
        # 执行失败 或 需要人工处理，转给节点处理人或安全责任人
        if "status" in process_result and (
            process_result["status"]["state"] in SOPSTaskStatus.get_failed_status()
            or (process_result["status"]["state"] in SOPSTaskStatus.get_success_status() and not auto_close_risk)
        ):
            self.risk.current_operator = self.load_last_operator() or self.load_processor()
        # 其他情况处理人为空
        else:
            self.risk.current_operator = []
        self.risk.save(update_fields=["current_operator"])

    def update_status(self, process_result: dict, **kwargs) -> None:
        # 套餐状态回写前复查：期间被人工关闭则跳过（BKSEC 1578946 并发一致性）
        if _skip_status_update_if_closed(self.risk.risk_id, self.__class__.__name__):
            return
        auto_close_risk = self.get_auto_close_risk(pa_config=kwargs.get("pa_config"))
        # 执行失败 或 处理成功且不自动关单，转给安全责任人
        if "status" in process_result and (
            process_result["status"]["state"] in SOPSTaskStatus.get_failed_status()
            or (process_result["status"]["state"] in SOPSTaskStatus.get_success_status() and not auto_close_risk)
        ):
            self.risk.status = RiskStatus.AWAIT_PROCESS
        else:
            self.risk.status = RiskStatus.AUTO_PROCESS
        update_fields = ["status"]
        if self._record_bksec_push_failure(process_result):
            update_fields.append("bksec_push_status")
        self.risk.save(update_fields=update_fields)

    def _record_bksec_push_failure(self, process_result: dict) -> bool:
        """内置发单套餐失败时记推送失败。已经推送成功的不改回失败，其他套餐不写这个字段。"""

        status = (process_result or {}).get("status") or {}
        if status.get("state") not in SOPSTaskStatus.get_failed_status():
            return False
        if self.risk.bksec_push_status == BkSecPushStatus.SUCCESS:
            return False
        if not self._failed_task_is_builtin_pa(process_result):
            return False
        self.risk.bksec_push_status = BkSecPushStatus.FAILED
        return True

    def _failed_task_is_builtin_pa(self, process_result: dict) -> bool:
        """这次失败的任务是否落在 BKSEC 内置发单套餐上。"""

        pa_id = (process_result or {}).get("pa_id")
        if pa_id in (None, "", 0):
            node = getattr(self, "_reused_task_node", None)
            if node is not None:
                pa_id = (getattr(node, "process_result", None) or {}).get("pa_id")
        if pa_id not in (None, "", 0):
            pa = ProcessApplication.objects.filter(id=pa_id).only("id", "is_builtin").first()
            return bool(pa and pa.is_builtin)
        if getattr(self, "_reused_task_node", None) is not None:
            return False
        return bool(self.process_application and self.process_application.is_builtin)

    def _pa_config_from_latest_approval(self) -> Optional[dict]:
        """最后一条是审批节点且记下了本次套餐时，返回这份配置。更早的执行中任务不属于这次审批。"""

        last = self.risk.last_history
        if last is None or getattr(getattr(last, "_state", None), "adding", True):
            return None
        if last.action != ForApprove.__name__:
            return None
        pa_config = (last.extra or {}).get("pa_config")
        if not isinstance(pa_config, dict) or not pa_config.get("pa_id"):
            return None
        return pa_config

    def _refresh_existing_task(self) -> Optional[dict]:
        """刷新已有套餐任务。标准运维里仍在执行的才复用；已结束的写回所属节点并结束这条记录。"""
        node, task_id = self._locate_open_task()
        if not task_id:
            return None
        # 无论后续提前返回还是正常回写，状态都归属该任务节点，避免落到 last_history 的其他节点。
        self._reused_task_node = node
        # 查询状态是幂等操作。异常统一抛出，由 process_one_risk 计数并封顶转人工，
        # 避免依赖不稳定的错误码/HTTP 状态码分类。
        existing_status = ((node.process_result or {}).get("status") or {}) if node is not None else {}
        reused_terminal = existing_status.get("state") in SOPSTaskStatus.get_finished_status()
        if reused_terminal:
            # 回调/同步已写入终态时直接复用，避免链式推进再次回源 SOPS。
            status = existing_status
        else:
            status = api.bk_sops.get_task_status(task_id=task_id, bk_biz_id=settings.DEFAULT_BK_BIZ_ID)
        decision = resolve_sops_status_write_decision(
            node.process_result if node is not None else None,
            existing_status,
            status,
        )
        if decision in (SOP_STATUS_WRITE_CONFLICT, SOP_STATUS_WRITE_TERMINAL_KEEP):
            logger.warning(
                "[AutoProcess] status write skipped decision=%s node_id=%s task_id=%s existing=%s incoming=%s",
                decision,
                getattr(node, "id", None),
                task_id,
                existing_status.get("state"),
                status.get("state"),
            )
            return {"status": existing_status or status}
        if decision == SOP_STATUS_WRITE_RETRY_GRACE:
            logger.info(
                "[AutoProcess] retry grace skip stale failure node_id=%s task_id=%s",
                getattr(node, "id", None),
                task_id,
            )
            return {"status": {"state": SOPSTaskStatus.RUNNING.value}}
        process_result = {"status": status}
        process_result = self._attach_failure_hint(process_result, task_id=task_id)
        # 本地 RUNNING 只是候选。真实状态已结束时立刻标完成，后续不再凭这个字段复用。
        # 本轮仍返回终态，风险状态机才能离开自动处理，而不会另建一条任务。
        if status.get("state") in SOPSTaskStatus.get_finished_status():
            if reused_terminal and node is not None and node.status == TicketNodeStatus.FINISHED:
                return process_result
            if not reused_terminal and node is not None:
                # 回源期间回调可能已写入终态，保存前锁内重读并按轮次/终态保护裁决，避免旧查询覆盖新结果。
                with transaction.atomic():
                    locked_node = TicketNode.objects.select_for_update().get(id=node.id)
                    locked_status = (locked_node.process_result or {}).get("status") or {}
                    locked_decision = resolve_sops_status_write_decision(
                        locked_node.process_result,
                        locked_status,
                        status,
                    )
                    if locked_decision in (SOP_STATUS_WRITE_CONFLICT, SOP_STATUS_WRITE_TERMINAL_KEEP):
                        logger.warning(
                            "[AutoProcess] query status write skipped decision=%s "
                            "node_id=%s task_id=%s existing=%s incoming=%s",
                            locked_decision,
                            locked_node.id,
                            task_id,
                            locked_status.get("state"),
                            status.get("state"),
                        )
                        return {"status": locked_status or status}
                    if locked_decision == SOP_STATUS_WRITE_RETRY_GRACE:
                        return {"status": {"state": SOPSTaskStatus.RUNNING.value}}
                    self._close_finished_task_node(locked_node, process_result)
                return process_result
            self._close_finished_task_node(node, process_result)
        return process_result

    def _locate_open_task(self):
        """定位可能仍在执行的正式套餐任务，返回 (所属节点, task_id)。"""
        # last_history 会被人工处理/新建等节点顶掉，只看它会误判为"没有任务"从而重复建单。
        # is_test=False：测试单同样记为 AutoProcess 且乐观写入执行中，
        # 若不排除，发过测试单的风险单会被判定为"已有任务"，正式派单不建任务。
        if self.trigger_node_id:
            trigger_node = TicketNode.objects.filter(
                id=self.trigger_node_id,
                risk_id=self.risk.risk_id,
                action=AutoProcess.__name__,
                is_test=False,
            ).first()
            if trigger_node:
                task_id = str((trigger_node.process_result or {}).get("task", {}).get("task_id", "") or "")
                if task_id:
                    return trigger_node, task_id
        running_node = (
            TicketNode.objects.filter(
                risk_id=self.risk.risk_id,
                action=AutoProcess.__name__,
                status=TicketNodeStatus.RUNNING,
                is_test=False,
            )
            .order_by("-timestamp")
            .first()
        )
        if running_node:
            task_id = str((running_node.process_result or {}).get("task", {}).get("task_id", "") or "")
            if task_id:
                return running_node, task_id
        last = self.risk.last_history
        if last is None or getattr(last._state, "adding", True):
            return None, ""
        task_id = str((last.process_result or {}).get("task", {}).get("task_id", "") or "")
        if task_id:
            return last, task_id
        return None, ""

    def _close_finished_task_node(self, node: Optional[TicketNode], process_result: dict) -> None:
        """把终态写回持有该任务的节点，并标成已完成。不写到后来插入的人工处理节点。"""
        if node is None or getattr(node._state, "adding", True):
            return
        merged = dict(node.process_result or {})
        merged.update(process_result)
        node.process_result = merged
        node.status = TicketNodeStatus.FINISHED
        node.last_synced_at = timezone.now()
        update_fields = ["process_result", "status", "last_synced_at"]
        if "duration" in process_result:
            node.duration = process_result["duration"]
            update_fields.append("duration")
        node.save(update_fields=update_fields)

    def record_history(self, process_result: dict, **kwargs) -> None:
        # 首次执行记录完整信息
        if "task" in process_result:
            return super().record_history(process_result, **kwargs)
        # 状态刷新写回任务所属节点。last_history 可能已是刚插入的人工处理节点。
        if "status" in process_result:
            node = self._reused_task_node or self.risk.last_history
            if node is None or getattr(node._state, "adding", True):
                return
            current_status = process_result.get("status") or {}
            history_status = (node.process_result or {}).get("status") or {}
            update_fields = []
            if current_status.get("state") != history_status.get("state"):
                merged = dict(node.process_result or {})
                merged.update(process_result)
                node.process_result = merged
                node.last_synced_at = timezone.now()
                update_fields.append("process_result")
                update_fields.append("last_synced_at")
                # duration 任务耗时写入执行记录
                if "duration" in process_result:
                    node.duration = process_result["duration"]
                    update_fields.append("duration")
            # 实际开始时间落库（初次同步可能仅有状态没有开始时间，后续刷新到再补）
            start_ts = calc_task_start_timestamp(current_status)
            if start_ts is not None and node.sops_start_time != start_ts:
                node.sops_start_time = start_ts
                update_fields.append("sops_start_time")
            elif node.sops_start_time is None:
                node.sops_start_time = node.timestamp
                update_fields.append("sops_start_time")
            if update_fields:
                node.save(update_fields=update_fields)

    def build_history(self, process_result: dict, *args, **kwargs) -> dict:
        history = {**kwargs}
        # 参数未传递 且 上一个审批节点有配置
        if (
            not kwargs.get("pa_config")
            and self.risk.last_history.action == ForApprove.__name__
            and self.risk.last_history.extra.get("pa_config")
        ):
            history["pa_config"] = self.risk.last_history.extra["pa_config"]
        return history

    def post_process(self, process_result: dict, *args, **kwargs) -> None:
        auto_close_risk = self.get_auto_close_risk(pa_config=kwargs.get("pa_config"))
        # 状态为完成 且 要自动关单
        # 状态为任意结束状态 且 误报
        flow_success = process_result["status"]["state"] in SOPSTaskStatus.get_success_status() and auto_close_risk
        flow_finished_and_misreport = (
            process_result["status"]["state"] in SOPSTaskStatus.get_finished_status()
            and self.risk.risk_label == RiskLabel.MISREPORT
        )
        if flow_success or flow_finished_and_misreport:
            close_handler = CloseRisk(risk_id=self.risk.risk_id, operator=self.operator)
            close_handler.close_reason = (
                CloseReason.MISREPORT.value if flow_finished_and_misreport else CloseReason.AUTO_CLOSE.value
            )
            close_handler.run(description=gettext("套餐执行成功后自动关单"))
            return
        # 套餐执行失败：状态为失败态（FAILED/REVOKED/EXPIRED），发 package_failed 通知。
        # 仅用 get_failed_status 判断，避免「执行成功但未自动关单（FINISHED 且 auto_close_risk=False）」
        # 落入结束态分支被误发失败提醒。
        if process_result["status"]["state"] in SOPSTaskStatus.get_failed_status():
            self._emit_package_failed()
        # 套餐失败或成功但未自动关单，落点为待处理时补发风险处理通知；失败场景必须先发 package_failed。
        if self._enters_await_process():
            self._emit_notice_event(EventType.RISK_PROCESS.value)

    def _emit_package_failed(self) -> None:
        """新链路：处理套餐执行失败触发 package_failed 通知。"""
        from apps.notice.constants import EventType
        from apps.notice.send_service import emit_notice_event
        from services.web.risk.deadline import get_current_cycle_no
        from services.web.risk.notice_target import build_notice_batches

        try:
            batches = build_notice_batches(
                self.risk,
                ["processor", "follower"],
                scene_id=self.risk.scene_id,
            )
            if not batches:
                return
            emit_notice_event(
                event_type=EventType.PACKAGE_FAILED.value,
                risk_id=self.risk.risk_id,
                scene_id=self.risk.scene_id or 0,
                cycle_no=get_current_cycle_no(self.risk.risk_id),
                batches=batches,
                source_id=self.risk.last_history.id if self.risk.last_history else None,
            )
        except Exception as err:  # NOCC:broad-except(通知失败不阻断主流程)
            logger.exception("[EmitPackageFailedEventFailed] risk_id=%s, err=%s", self.risk.risk_id, err)

    def get_auto_close_risk(self, pa_config: dict = None) -> bool:
        # 优先使用参数
        if pa_config:
            return pa_config["auto_close_risk"]
        # 其次使用上个审批节点或当前节点的配置
        if self.risk.last_history.extra.get("pa_config"):
            return self.risk.last_history.extra["pa_config"]["auto_close_risk"]
        # 使用绑定的规则的配置
        return self.rule.auto_close_risk


class ReOpen(RiskFlowBaseHandler):
    """
    重开单据
    """

    name = gettext_lazy("重开风险")
    allowed_status = [RiskStatus.CLOSED]

    def pre_check(self, *args, **kwargs) -> None:
        if self.risk.status not in self.allowed_status:
            raise RiskStatusInvalid(message=RiskStatusInvalid.MESSAGE % self.risk.status)

    def process(self, new_operators: List[str], description: str = None, *args, **kwargs) -> dict:
        return {}

    def update_status(self, process_result: dict, *args, **kwargs) -> None:
        # 只在关单状态重置状态
        if self.risk.status == RiskStatus.CLOSED:
            self.risk.status = RiskStatus.AWAIT_PROCESS
            self.risk.save(update_fields=["status"])
            # 新链路：重开递增 cycle_no，重置计时/催单次数/升级状态
            from services.web.risk.deadline import get_current_cycle_no, reopen_deadline

            reopen_deadline(risk=self.risk, new_cycle_no=get_current_cycle_no(self.risk.risk_id) + 1, config={})

    def update_operator(self, process_result: dict, *args, **kwargs) -> None:
        # 只在关单状态修改当前处理人
        if self.risk.status == RiskStatus.CLOSED:
            self.risk.current_operator = kwargs["new_operators"]
            self.risk.save(update_fields=["current_operator"])

    def build_history(self, process_result: dict, *args, **kwargs) -> dict:
        return kwargs


class MisReport(RiskFlowBaseHandler):
    """
    误报
    """

    name = gettext_lazy("误报")

    def pre_check(self, *args, **kwargs) -> None:
        if self.risk.status == RiskStatus.PENDING_CONFIRM:
            raise RiskStatusInvalid(message="待确认状态不能执行此操作")
        # 检查风险标签
        if self.risk.risk_label != RiskLabel.NORMAL:
            raise RiskStatusInvalid(message=RiskStatusInvalid.MESSAGE % self.risk.risk_label)

    def process(self, description: str, revoke_process: bool, *args, **kwargs) -> dict:
        # 若上一个节点为审批节点，需要关单
        if self.risk.last_history.action == ForApprove.__name__:
            resource.risk.force_revoke_approve_ticket(risk_id=self.risk.risk_id, node_id=self.risk.last_history.id)
        # 终止自动处理节点
        if revoke_process and self.risk.last_history.action == AutoProcess.__name__:
            resource.risk.force_revoke_auto_process(risk_id=self.risk.risk_id, node_id=self.risk.last_history.id)
        # 标记误报
        self.risk.risk_label = RiskLabel.MISREPORT
        self.risk.save(update_fields=["risk_label"])
        return {}

    def update_status(self, process_result: dict, *args, **kwargs) -> None:
        pass

    def update_operator(self, process_result: dict, *args, **kwargs) -> None:
        self.risk.current_operator = []
        self.risk.save(update_fields=["current_operator"])

    def build_history(self, process_result: dict, *args, **kwargs) -> dict:
        return kwargs

    def post_process(self, process_result: dict, *args, **kwargs) -> None:
        # 强制终止 或 上一个节点不是处理套餐
        if kwargs["revoke_process"] or not self.risk.last_history.action == AutoProcess.__name__:
            close_handler = CloseRisk(risk_id=self.risk.risk_id, operator=self.operator)
            close_handler.close_reason = CloseReason.MISREPORT.value
            close_handler.run(description=gettext("%s 标记误报，系统自动关单") % self.operator)


class ReOpenMisReport(RiskFlowBaseHandler):
    """
    解除误报
    """

    name = gettext_lazy("解除误报")

    def pre_check(self, *args, **kwargs) -> None:
        if self.risk.risk_label != RiskLabel.MISREPORT:
            raise RiskStatusInvalid(message=RiskStatusInvalid.MESSAGE % self.risk.risk_label)

    def process(self, new_operators: List[str], *args, **kwargs) -> dict:
        self.risk.risk_label = RiskLabel.NORMAL
        self.risk.save(update_fields=["risk_label"])
        return {}

    def update_status(self, process_result: dict, *args, **kwargs) -> None:
        pass

    def update_operator(self, process_result: dict, *args, **kwargs) -> None:
        pass

    def build_history(self, process_result: dict, *args, **kwargs) -> dict:
        if self.risk.status != RiskStatus.CLOSED:
            return {"description": gettext("原套餐继续执行")}
        return {"description": gettext("指定处理人：%s") % ";".join(kwargs["new_operators"])}

    def post_process(self, process_result: dict, *args, **kwargs) -> None:
        if self.risk.status == RiskStatus.CLOSED:
            ReOpen(risk_id=self.risk.risk_id, operator=self.operator).run(
                new_operators=kwargs["new_operators"],
                description=gettext("%s 解除误报，系统自动重开单据") % self.operator,
            )


class CustomProcess(RiskFlowBaseHandler):
    """
    人工处理，仅用于流转
    """

    name = gettext_lazy("人工处理")

    def process(self, *args, **kwargs) -> dict:
        return {}

    def update_status(self, process_result: dict, *args, **kwargs) -> None:
        pass

    def update_operator(self, process_result: dict, *args, **kwargs) -> None:
        pass

    def build_history(self, process_result: dict, *args, **kwargs) -> dict:
        return {"action": "CustomProcess", **kwargs}


class RiskExperienceRecord(CustomProcess):
    """
    保存风险处理经验（纯留痕，不变更状态/处理人/展示状态）
    """

    name = gettext_lazy("风险处理经验")
    # 每次保存都是一次独立留痕，不做历史去重
    allow_duplicate_history = True

    def pre_check(self, *args, **kwargs) -> None:
        pass

    def sync_display_status(self):
        pass

    def build_history(self, process_result: dict, *args, **kwargs) -> dict:
        return {"description": kwargs.get("description", "")}


class TransOperator(CustomProcess):
    """
    转单
    """

    name = gettext_lazy("转单")

    def process(self, **kwargs) -> dict:
        return {}

    def update_operator(self, process_result: dict, *args, **kwargs) -> None:
        self.risk.current_operator = kwargs["new_operators"]
        self.risk.save(update_fields=["current_operator"])

    def build_history(self, process_result: dict, *args, **kwargs) -> dict:
        history = super().build_history(process_result, *args, **kwargs)
        history.update({"new_operators": kwargs["new_operators"], "custom_action": self.__class__.__name__})
        return history

    def update_status(self, process_result: dict, **kwargs) -> None:
        self.risk.status = RiskStatus.AWAIT_PROCESS
        self.risk.save(update_fields=["status"])


class OperateFailed(RiskFlowBaseHandler):
    """
    自动处理异常
    """

    name = gettext_lazy("自动处理异常")

    def process(self, description: str, *args, **kwargs) -> dict:
        return {}

    def update_status(self, process_result: dict, *args, **kwargs) -> None:
        self.risk.status = RiskStatus.AWAIT_PROCESS
        self.risk.save(update_fields=["status"])

    def update_operator(self, process_result: dict, *args, **kwargs) -> None:
        self.risk.current_operator = self.load_processor()
        self.risk.save(update_fields=["current_operator"])

    def build_history(self, process_result: dict, *args, **kwargs) -> dict:
        return kwargs


class ConfirmRisk(RiskFlowBaseHandler):
    """
    风险确认 - 从 PENDING_CONFIRM 转为 NEW 并触发处理流程
    """

    name = gettext_lazy("风险确认")
    allowed_status = [RiskStatus.PENDING_CONFIRM]

    def pre_check(self, *args, **kwargs) -> None:
        if self.risk.status == RiskStatus.CLOSED:
            raise RiskStatusInvalid(message=RiskStatusInvalid.MESSAGE % self.risk.status)
        # 检查 allowed_status
        if self.allowed_status and self.risk.status not in self.allowed_status:
            raise RiskStatusInvalid(message=RiskStatusInvalid.MESSAGE % self.risk.status)

    def process(self, description: str = "", *args, **kwargs) -> dict:
        # 事务内使用 select_for_update 重新校验状态，防止并发确认
        with transaction.atomic():
            risk = Risk.objects.select_for_update().get(risk_id=self.risk.risk_id)
            if risk.status != RiskStatus.PENDING_CONFIRM:
                raise RiskStatusInvalid(message=f"风险状态已变更，当前状态：{risk.status}")
            # 更新状态
            risk.status = RiskStatus.NEW
            risk.display_status = RiskDisplayStatus.NEW
            risk.save(update_fields=["status", "display_status"])
        return {}

    def update_status(self, process_result: dict, *args, **kwargs) -> None:
        pass

    def update_operator(self, process_result: dict, *args, **kwargs) -> None:
        pass

    def record_history(self, process_result: dict, *args, **kwargs) -> None:
        self.record_create_node()
        super().record_history(process_result=process_result, *args, **kwargs)

    def post_process(self, process_result: dict, *args, **kwargs) -> None:
        transaction.on_commit(lambda: self._post_confirm_tasks(description=kwargs.get("description", "")))

    def _post_confirm_tasks(self, description: str = "") -> None:
        """事务提交后执行的任务：流转、渲染、通知、记录历史"""

        self.risk.refresh_from_db()
        NewRisk(risk_id=self.risk.risk_id, operator=self.operator).run(skip_record=True)
        # 链式推进（建单/建任务）放 worker，避免完整套餐跑在请求线程
        from services.web.risk.tasks import process_one_risk

        process_one_risk.delay(risk_id=self.risk.risk_id)
        try:
            RiskHandler().trigger_render_task(self.risk)
        except Exception as e:
            logger.exception(f"[ConfirmRenderFailed] risk_id={self.risk.risk_id}, err={e}")
        try:
            RiskHandler().send_risk_notice(self.risk)
        except Exception as e:
            logger.exception(f"[ConfirmNoticeFailed] risk_id={self.risk.risk_id}, err={e}")

    def build_history(self, process_result: dict, *args, **kwargs) -> dict:
        return {"description": kwargs.get("description", "")}


class ConfirmAsMisReport(RiskFlowBaseHandler):
    """
    风险确认为误报 - 直接关单
    """

    name = gettext_lazy("误报确认")
    allowed_status = [RiskStatus.PENDING_CONFIRM]

    def pre_check(self, *args, **kwargs) -> None:
        # 检查 CLOSED 状态（不调用 super() 避免 PENDING_CONFIRM 检查）
        if self.risk.status == RiskStatus.CLOSED:
            raise RiskStatusInvalid(message=RiskStatusInvalid.MESSAGE % self.risk.status)
        # 检查 allowed_status
        if self.allowed_status and self.risk.status not in self.allowed_status:
            raise RiskStatusInvalid(message=RiskStatusInvalid.MESSAGE % self.risk.status)

    def process(self, description: str = "", *args, **kwargs) -> dict:
        with transaction.atomic():
            risk = Risk.objects.select_for_update().get(risk_id=self.risk.risk_id)
            if risk.status != RiskStatus.PENDING_CONFIRM:
                raise RiskStatusInvalid(message=f"风险状态已变更，当前状态：{risk.status}")
            # 标记误报并关闭
            risk.risk_label = RiskLabel.MISREPORT
            risk.status = RiskStatus.CLOSED
            risk.display_status = RiskDisplayStatus.CLOSED
            risk.save(update_fields=["status", "display_status", "risk_label"])
        return {}

    def update_status(self, process_result: dict, *args, **kwargs) -> None:
        pass

    def update_operator(self, process_result: dict, *args, **kwargs) -> None:
        # 关单后清空处理人
        self.risk.current_operator = []
        self.risk.save(update_fields=["current_operator"])

    def sync_display_status(self) -> None:
        self.risk.display_status = RiskDisplayStatus.CLOSED

    def post_process(self, process_result: dict, *args, **kwargs) -> None:
        # 外部任务放到事务提交后执行，保证数据已落库
        transaction.on_commit(lambda: self._post_confirm_tasks(description=kwargs.get("description", "")))

    def _post_confirm_tasks(self, description: str = "") -> None:
        """事务提交后执行：风险关闭"""
        close_handler = CloseRisk(risk_id=self.risk.risk_id, operator=self.operator)
        close_handler.close_reason = CloseReason.MISREPORT.value
        close_handler.run(description=gettext("%s 标记误报，系统自动关单") % self.operator)

    def record_history(self, process_result: dict, *args, **kwargs) -> None:
        self.record_create_node()
        super().record_history(process_result=process_result, *args, **kwargs)

    def build_history(self, process_result: dict, *args, **kwargs) -> dict:
        # 记录确认说明和状态变更，供历史展示
        return {
            "description": kwargs.get("description", ""),
            "from_status": RiskStatus.PENDING_CONFIRM,
            "to_status": RiskStatus.CLOSED,
        }


# 自动流转 dispatcher 的固定遍历顺序，handler 的 match 决定当前步骤是否适用。
AUTO_FLOW_HANDLERS = (NewRisk, ForApprove, AutoProcess)


# 展示语义与流转执行解耦，历史节点仍按写入时的类名识别。
TICKET_NODE_ACTION_LABELS = {
    NewRisk.__name__: gettext_lazy("新建风险"),
    ConfirmRisk.__name__: gettext_lazy("确认风险"),
    ConfirmAsMisReport.__name__: gettext_lazy("确认为误报"),
    ForApprove.__name__: gettext_lazy("自动处理审批"),
    AutoProcess.__name__: gettext_lazy("自动套餐处理"),
    CustomProcess.__name__: gettext_lazy("人工处理"),
    TransOperator.__name__: gettext_lazy("转单"),
    CloseRisk.__name__: gettext_lazy("关单"),
    MisReport.__name__: gettext_lazy("标记误报"),
    ReOpen.__name__: gettext_lazy("重开风险"),
    ReOpenMisReport.__name__: gettext_lazy("解除误报"),
    OperateFailed.__name__: gettext_lazy("自动处理异常"),
    WHITELIST_NODE_ACTION: WHITELIST_NODE_ACTION_LABEL,
}


def extract_ticket_node_summary(node: TicketNode) -> dict:
    """只读业务说明，禁止将任务参数、审批表单和回调数据整体返回。"""
    extra = node.extra or {}
    if node.action == WHITELIST_NODE_ACTION:
        source = extra.get("whitelist") or {}
        keys = ("whitelist_type", "validity_text", "reason", "itsm_status_display", "reject_reason", "rejector")
    elif node.action in TICKET_NODE_ACTION_LABELS:
        source = extra
        keys = ("description",)
    else:
        return {}
    summary = {key: source[key] for key in keys if isinstance(source.get(key), str) and source[key]}
    operators = extra.get("new_operators")
    if isinstance(operators, list) and all(isinstance(user, str) for user in operators):
        summary["new_operators"] = operators
    status = (node.process_result or {}).get("status")
    if isinstance(status, dict):
        if node.action == ForApprove.__name__ and isinstance(status.get("approve_result"), bool):
            summary["approve_result"] = status["approve_result"]
        if node.action == AutoProcess.__name__ and isinstance(status.get("state"), str):
            summary["state"] = status["state"]
    return summary
