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
import json
import math
import re
from typing import List, Optional, Set, Tuple, Union

from bk_resource import resource
from blueapps.utils.logger import logger
from django.conf import settings
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone
from django.utils.translation import gettext
from rest_framework.settings import api_settings

from apps.meta.models import GlobalMetaConfig
from apps.meta.utils.format import preprocess_data
from apps.notice.constants import RelateType
from apps.notice.handlers import ErrorMsgHandler
from apps.notice.models import NoticeGroup
from apps.permission.handlers.actions import ActionEnum
from core.render import Jinja2Renderer, VariableUndefined
from services.web.risk.constants import (
    EVENT_DATA_SORT_FIELD,
    EVENT_TYPE_SPLIT_REGEX,
    RISK_SYNC_BATCH_SIZE,
    RISK_SYNC_START_TIME_KEY,
    RiskDisplayStatus,
    RiskEventDropReason,
    RiskEventProcessResult,
    RiskStatus,
)
from services.web.risk.handlers import EventHandler
from services.web.risk.models import Risk, UserType
from services.web.risk.observability import (
    RiskEventProcessCounter,
    build_invalid_reason,
)
from services.web.risk.parser import RiskNoticeParser
from services.web.risk.serializers import CreateRiskSerializer
from services.web.scene.constants import (
    BindingType,
    ResourceVisibilityType,
    SceneStatus,
)
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.strategy_v2.constants import DispatchMode, StrategyStatusChoices
from services.web.strategy_v2.models import Strategy, StrategyRule


class RiskHandler:
    """
    Deal with Risk
    """

    @classmethod
    def fetch_eligible_strategy_ids(cls, extra_filter: Optional[Q] = None) -> Set[str]:
        """
        获取可用策略ID集合（排除停用与草稿：草稿未部署不产生事件）
        """
        queryset = Strategy.objects.exclude(
            status__in=[StrategyStatusChoices.DISABLED.value, StrategyStatusChoices.DRAFT.value]
        )
        if extra_filter:
            queryset = queryset.filter(extra_filter)
        return set(queryset.values_list("strategy_id", flat=True))

    def generate_risk(
        self,
        event: dict,
        eligible_strategy_ids: Set[str],
        manual: bool = False,
        counter: Optional[RiskEventProcessCounter] = None,
    ):
        """
        生成风险
        :param event: 事件
        :param eligible_strategy_ids: 可用策略ID集合
        :param manual: 是否手动创建
        :param counter: 处理结果计数器；不传时自建并在本条处理完后上报（单条入口）
        """
        own_counter = counter is None
        counter = counter if counter is not None else RiskEventProcessCounter()
        # create_risk 正常返回时各出口已记过结果；之后的渲染、通知失败不重复记异常
        create_finished = False
        try:
            is_create, risk = self.create_risk(event, eligible_strategy_ids, manual=manual, counter=counter)
            create_finished = True
            if risk:
                # 触发渲染任务
                self.trigger_render_task(risk)
            if is_create:
                self.send_risk_notice(risk)

                from services.web.risk.tasks import process_risk_ticket

                process_risk_ticket(risk_id=risk.risk_id, manual=manual)
            return risk.risk_id if risk else None
        except Exception as err:  # NOCC:broad-except(需要处理所有错误)
            if not create_finished:
                counter.record(event, RiskEventProcessResult.FAILED.value, RiskEventDropReason.EXCEPTION.value)
            logger.exception("[CreateRiskFailed] Event: %s; Error: %s", json.dumps(event), err)
            ErrorMsgHandler(
                title=gettext("Create Risk Failed"),
                content=gettext("Strategy ID: %s; Raw Event ID:\t%s")
                % (
                    event.get("strategy_id"),
                    event.get("raw_event_id"),
                ),
            ).send()
            if manual:
                raise err
        finally:
            if own_counter:
                counter.flush()

    def generate_risk_from_event(
        self, start_time: datetime.datetime, end_time: datetime.datetime, extra_filter: Optional[Q] = None
    ) -> None:
        """
        从事件生成风险
        """
        eligible_strategy_ids = self.fetch_eligible_strategy_ids(extra_filter=extra_filter)
        events = self.load_events(start_time, end_time)
        # 一个时间片共用一个计数器，处理完后聚合上报一次，避免逐条投递监控任务
        counter = RiskEventProcessCounter()
        try:
            for event in events:
                self.generate_risk(event, eligible_strategy_ids, counter=counter)
        finally:
            counter.flush()

    @staticmethod
    def _record(counter: Optional[RiskEventProcessCounter], event: dict, result: str, reason: str = "") -> None:
        """把处理结果记入计数器；未传计数器（如直接调用 create_risk）时不做任何事"""

        if counter is not None:
            counter.record(event, result, reason)

    def load_events(self, start_time: datetime.datetime, end_time: datetime.datetime) -> List[dict]:
        """
        加载事件
        """

        # 加载数据
        data = EventHandler.search_all_event(
            namespace=settings.DEFAULT_NAMESPACE,
            start_time=start_time.strftime(api_settings.DATETIME_FORMAT),
            end_time=end_time.strftime(api_settings.DATETIME_FORMAT),
            page=1,
            page_size=RISK_SYNC_BATCH_SIZE,
            sort_list=EVENT_DATA_SORT_FIELD,
            include_end_time=False,
        )
        logger.info("[LoadEventSuccess] Total %d", len(data))

        # 存储起始时间
        GlobalMetaConfig.set(config_key=RISK_SYNC_START_TIME_KEY, config_value=math.floor(end_time.timestamp()))

        return data

    @classmethod
    def render_risk_title(cls, create_params: dict) -> Optional[str]:
        """
        生成风险标题: 获取发现规则中的risk_title
        自动处理变量中的 list 类型，渲染为逗号拼接的字符串
        """
        create_params = create_params.copy()
        title_template = create_params.pop("_title_template", None)
        if not title_template:
            return None

        # 事件证据为字符串需要转换成列表，并取第一条字典数据
        try:
            event_evidence = json.loads(create_params["event_evidence"])[0]
        except (json.JSONDecodeError, IndexError, KeyError):
            event_evidence = {}
        create_params["event_evidence"] = event_evidence

        processed_params = preprocess_data(create_params)

        try:
            risk_title = Jinja2Renderer(undefined=VariableUndefined, autoescape=True).jinja_render(
                title_template,
                processed_params,  # 使用预处理后的参数
            )
            return risk_title
        except Exception as err:  # NOCC:broad-except(需要处理所有错误)
            logger.exception(
                "[RenderRiskTitleFailed] risk_title: %s; risk_content: %s; err: %s",
                title_template,
                create_params,
                err,
            )
            return title_template

    def gen_risk_create_params(self, event: dict, counter: Optional[RiskEventProcessCounter] = None) -> dict:
        """
        构造建单参数；传入 counter 时，事件因规则问题被丢弃会记入计数器
        """

        create_params = {
            "event_content": event.get("event_content"),
            "raw_event_id": event["raw_event_id"],
            "strategy_id": event["strategy_id"],
            "event_evidence": event.get("event_evidence"),
            "event_type": self.parse_event_type(event.get("event_type")),
            "event_data": event.get("event_data"),
            "event_time": datetime.datetime.fromtimestamp(event["event_time"] / 1000),
            "event_end_time": datetime.datetime.fromtimestamp(event["event_time"] / 1000),
            "event_source": event.get("event_source"),
            "operator": self.parse_operator(event.get("operator")),
        }
        strategy_rule_id = event.get("strategy_rule_id")
        rule: Optional[StrategyRule] = None
        if strategy_rule_id:
            # 只查询活动规则，规则已删除则丢弃事件
            rule = StrategyRule.objects.filter(rule_id=strategy_rule_id).first()
            if rule is not None and rule.strategy_id != event["strategy_id"]:
                # 事件的规则归属与策略不一致
                logger.warning(
                    "[CreateRisk] rule %s not belong to strategy %s, discard event",
                    strategy_rule_id,
                    event["strategy_id"],
                )
                self._record(
                    counter, event, RiskEventProcessResult.DROPPED.value, RiskEventDropReason.RULE_MISMATCH.value
                )
                return None
            if rule is None:
                # 规则已删除：延迟事件应丢弃，避免使用已删除规则建单
                logger.warning(
                    "[CreateRisk] rule %s not found (deleted?), discard event for strategy %s",
                    strategy_rule_id,
                    event["strategy_id"],
                )
                self._record(
                    counter, event, RiskEventProcessResult.DROPPED.value, RiskEventDropReason.RULE_DELETED.value
                )
                return None
        # 存量事件strategy_rule_id为空，需要从本地DB去查rule
        if rule is None:
            rule_order = (
                Strategy.objects.filter(strategy_id=event["strategy_id"]).values_list("rule_order", flat=True).first()
            )
            if rule_order:
                # 只查询活动规则，规则已删除则使用策略级配置
                rule = StrategyRule.objects.filter(rule_id=rule_order[0]).first()
        # 规则级元信息（优先级：规则 > 策略；策略级回退覆盖模型策略与窗口期事件）
        strategy = Strategy.objects.filter(strategy_id=event["strategy_id"]).first()
        create_params["strategy_rule_id"] = rule.rule_id if rule else None
        create_params["risk_level"] = (rule.risk_level if rule else None) or (strategy.risk_level if strategy else None)
        create_params["risk_hazard"] = (rule.risk_hazard if rule else None) or (
            strategy.risk_hazard if strategy else None
        )
        create_params["risk_guidance"] = (rule.risk_guidance if rule else None) or (
            strategy.risk_guidance if strategy else None
        )
        create_params["_title_template"] = (rule.risk_title if rule else None) or (
            strategy.risk_title if strategy else None
        )
        create_params["title"] = self.render_risk_title(create_params)
        create_params.pop("_title_template", None)
        return create_params

    def create_risk(
        self,
        event: dict,
        eligible_strategy_ids: Set[str],
        manual: bool = False,
        counter: Optional[RiskEventProcessCounter] = None,
    ) -> Tuple[bool, Optional[Risk]]:
        """
        创建或更新风险
        :param counter: 处理结果计数器，由 generate_risk 传入；返回值保持二元组不变
        """

        # 校验数据
        serializer = CreateRiskSerializer(data=event)
        if not serializer.is_valid():
            logger.error("[CreateRiskFailed] Event Invalid: %s", json.dumps(event))
            self._record(counter, event, RiskEventProcessResult.DROPPED.value, build_invalid_reason(serializer.errors))
            return False, None
        event = serializer.validated_data

        # 若关联策略已停用，则不生成风险
        event_strategy_id = event["strategy_id"]
        if event_strategy_id not in eligible_strategy_ids:
            logger.info(
                "[SkipCreateRisk] Strategy not found. strategy_id=%s, raw_event_id=%s",
                event["strategy_id"],
                event.get("raw_event_id"),
            )
            self._record(counter, event, RiskEventProcessResult.SKIPPED.value)
            return False, None

        # 构建建单参数，避免旧 SQL 未重建窗口期事件因规则 ID 为空导致去重错位、重复建单
        # 因规则问题丢弃时，gen_risk_create_params 内部已记入计数器
        create_params = self.gen_risk_create_params(event, counter=counter)
        if create_params is None:
            return False, None

        # 手动创建事件在建单前即标记同步/录入中状态（与场景解析顺序无关，提前固化）
        if manual:
            create_params["manual_synced"] = False
            create_params["display_status"] = RiskDisplayStatus.STAND_BY

        # 全局策略走分派匹配（未命中规则会直接 raise，视为配置错误，不建单）；
        # 场景策略取策略绑定场景（场景固定，不会跨场景）。
        dispatch_result = self._match_dispatch(event, create_params)
        if dispatch_result is not None:
            target_scene_id = dispatch_result.target_scene_id
        else:
            target_scene_id = self._get_strategy_scene_id(event["strategy_id"])

        from services.web.risk.whitelist.service import intercept_whitelist

        if intercept_whitelist(event, create_params, target_scene_id):
            self._record(counter, event, RiskEventProcessResult.DROPPED.value, RiskEventDropReason.WHITELIST_HIT.value)
            return False, None

        # 检查是否有已存在的
        # 策略ID相同，原始事件ID相同，命中发现规则相同，场景相同，不为关单状态或事件时间小于最后发现时间
        # 若未关单，则不创建新风险
        # 若事件时间小于最后发现时间，则应当收敛风险
        risk = (
            Risk.objects.filter(
                Q(
                    Q(
                        strategy_id=event["strategy_id"],
                        raw_event_id=event["raw_event_id"],
                        strategy_rule_id=create_params["strategy_rule_id"],
                        scene_id=target_scene_id,
                    )
                    & Q(
                        ~Q(status=RiskStatus.CLOSED)
                        | Q(
                            event_end_time__gte=datetime.datetime.fromtimestamp(
                                event["event_time"] / 1000, tz=timezone.get_default_timezone()
                            )
                        )
                    )
                )
            )
            .order_by("-event_time")
            .first()
        )

        # 存在则更新结束时间, 风险事件描述
        if risk:
            last_end_time = event["event_time"] / 1000
            logger.info("[UpdateRisk] Risk exists. risk_id=%s; last_end_time=%s", risk.risk_id, last_end_time)
            # 只在事件的时间更新的时候存储
            if risk.event_end_time.timestamp() < last_end_time:
                risk.event_end_time = datetime.datetime.fromtimestamp(last_end_time)
                risk.event_data = event.get("event_data")
                risk.save(update_fields=["event_end_time", "event_data"])
            if event.get("event_content") and risk.event_content != event["event_content"]:
                risk.event_content = event["event_content"]
                risk.save(update_fields=["event_content"])
            if event.get("event_type") and risk.event_type != event["event_type"]:
                risk.event_type = self.parse_event_type(event.get("event_type"))
                risk.save(update_fields=["event_type"])
            if event.get("operator") and risk.operator != event["operator"]:
                risk.operator = self.parse_operator(event.get("operator"))
                risk.save(update_fields=["operator"])
            # 场景归一
            if risk.scene_id != target_scene_id:
                risk.scene_id = target_scene_id
                risk.save(update_fields=["scene_id"])
            self._record(counter, event, RiskEventProcessResult.UPDATED.value)
            return False, risk

        # 不存在则创建
        # 建单 + 分派信息固化 + 场景绑定需保持原子：中途失败整体回滚
        with transaction.atomic():
            # fail-closed：事务内锁定并校验目标场景存在且未删除、可用，
            # 避免场景删除/禁用与建单并发时提交无效或无场景 Risk（列表/IAM/Provider 将失效）
            if not target_scene_id:
                raise ValueError(gettext("风险归属场景为空（策略[%s]未绑定场景或分派规则未命中场景），拒绝建单") % event["strategy_id"])
            scene = Scene.objects.select_for_update().filter(pk=target_scene_id, is_deleted=False).first()
            if scene is None:
                raise ValueError(gettext("风险归属场景[%s]不存在或已删除，拒绝建单") % target_scene_id)
            if getattr(scene, "status", None) != SceneStatus.ENABLED:
                raise ValueError(gettext("风险归属场景[%s]已禁用，拒绝建单") % target_scene_id)

            risk: Risk = Risk.objects.create(**create_params)
            risk.scene_id = target_scene_id
            risk.save(update_fields=["scene_id"])
            if dispatch_result is not None:
                # 将分派结果（dispatch_rule/confirmer）固化到风险单，后续分派规则编辑不影响已产生单据
                self._apply_dispatch(risk, dispatch_result)
            else:
                # 场景策略：生成时固化关注人名单与通知组快照（含通知方式，供后续通知与追溯）
                self._snapshot_scene_followers(risk)
            # 创建时限实例（含未启用占位），固化原始配置与解析有效值
            self._create_deadline(risk, dispatch_result)
            # 时限实例里的升级用户组在实例创建后确定，此时再固化进 notice_target_snapshot.escalation
            self._sync_escalation_snapshot(risk, dispatch_result)
        logger.info("[CreateRisk] Risk created. risk_id=%s", risk.risk_id)
        self._record(counter, event, RiskEventProcessResult.CREATED.value)

        if dispatch_result is not None and dispatch_result.dispatch_mode == DispatchMode.AFTER_CONFIRM:
            # 待确认阶段不渲染报告、不通知关注人/处理人、不自动流转（确认后触发），
            # 仅通知确认人；事务提交后发送，保证接收人收到通知时数据已落库
            self._send_confirm_notice(risk, risk.confirmer)
            self._emit_confirm_event(risk)
            return False, risk
        # 直接分派（direct）与场景策略一致：进入 NewRisk 流转
        return True, risk

    def _match_dispatch(self, event: dict, create_params: dict):
        """
        全局策略分派匹配：按 dispatch_rule_order 首匹配分派规则

        :return:
            - None: 场景策略
            - DispatchResult: 分派结果，全局策略：
                - matched (bool): 是否命中
                - rule (DispatchRule): 命中的分派规则
                - dispatch_mode (str): 分派方式（direct/after_confirm）
                - target_scene_id (int): 目标场景 ID
                - processor (List[int]): 处理人通知组 ID 列表
                - follower (List[int]): 关注人通知组 ID 列表
                - confirmer (List[int]): 确认人通知组 ID 列表
        """
        from services.web.strategy_v2.handlers.dispatch import match_dispatch_rule

        # 策略绑定类型：platform_binding 才走分派
        binding_type = (
            ResourceBinding.objects.filter(
                resource_type=ResourceVisibilityType.STRATEGY,
                resource_id=str(event["strategy_id"]),
            )
            .values_list("binding_type", flat=True)
            .first()
        )
        if binding_type != BindingType.PLATFORM_BINDING:
            return None
        strategy = Strategy.objects.filter(strategy_id=event["strategy_id"]).first()
        if strategy is None:
            return None
        # ctx：事件字段
        ctx = {**event}
        dispatch_result = match_dispatch_rule(ctx, strategy=strategy)
        if not dispatch_result.matched:
            logger.error(
                "[DispatchRisk] no dispatch rule matched. strategy_id=%s, raw_event_id=%s",
                event["strategy_id"],
                event.get("raw_event_id"),
            )
            raise ValueError(gettext("全局策略[%s]分派规则未命中且无默认兜底规则，请检查策略分派规则配置") % event["strategy_id"])
        return dispatch_result

    def _apply_dispatch(self, risk: Risk, dispatch_result) -> None:
        """
        将分派结果固化到风险单（dispatch_rule 快照）
        - after_confirm：额外固化确认人并进入待确认状态
        - direct：无需确认人，直接分派，由调用方进入 NewRisk 流转
        """
        risk.dispatch_rule_id = dispatch_result.rule.rule_id
        update_fields = ["dispatch_rule"]
        parser = RiskNoticeParser(risk=risk)
        confirmers = []
        if dispatch_result.dispatch_mode == DispatchMode.AFTER_CONFIRM:
            confirmers = list(NoticeGroup.objects.filter(group_id__in=dispatch_result.confirmer))
            risk.confirmer = parser.parse_groups(confirmers)
            # display_status 同步，否则列表页展示为空；周期任务 process_one_risk 的 match 无该分支会跳过，
            risk.status = RiskStatus.PENDING_CONFIRM
            risk.display_status = RiskDisplayStatus.PENDING_CONFIRM
            update_fields += ["confirmer", "status", "display_status"]
        # 固化处理人与关注人
        processors = list(NoticeGroup.objects.filter(group_id__in=dispatch_result.processor))
        risk.current_operator = parser.parse_groups(processors)
        followers = list(NoticeGroup.objects.filter(group_id__in=dispatch_result.follower))
        risk.notice_users = parser.parse_groups(followers)
        # 快照关注人通知组完整信息（发送通知按快照的用户与通知方式）
        risk.notice_group_snapshot = parser.parse_groups_snapshot(followers)
        update_fields += ["current_operator", "notice_users", "notice_group_snapshot"]
        # 新链路：按角色固化用户组配置快照（含机器人群绑定；角色成员按当前处理人上下文展开固化）
        # escalation 统一在 _sync_escalation_snapshot 中补入（此处先保留空列表作为占位）
        from services.web.risk.notice_target import build_target_snapshot

        risk.notice_target_snapshot = build_target_snapshot(
            processor=processors,
            follower=followers,
            confirmer=confirmers if dispatch_result.dispatch_mode == DispatchMode.AFTER_CONFIRM else [],
            risk=risk,
        )
        update_fields += ["notice_target_snapshot"]
        risk.save(update_fields=update_fields)
        # 为确认人授予查看权限，使其能打开详情核实
        if risk.confirmer:
            risk.auth_users(action=ActionEnum.LIST_RISK.id, users=risk.confirmer, user_type=UserType.CONFIRMER)

    def _snapshot_scene_followers(self, risk: Risk) -> None:
        """
        场景策略：生成时固化关注人名单与通知组快照

        关注组来源：
        1. 命中发现规则：StrategyRule.follower
        2. 未命中规则：Strategy.notice_groups

        """

        strategy = Strategy.objects.filter(strategy_id=risk.strategy_id).first()
        if not strategy:
            return

        follower_group_ids = strategy.notice_groups or []
        if getattr(risk, "strategy_rule_id", None):
            from services.web.strategy_v2.models import StrategyRule

            rule = StrategyRule._base_manager.filter(rule_id=risk.strategy_rule_id).first()
            if rule and rule.follower:
                follower_group_ids = rule.follower

        notice_groups = list(NoticeGroup.objects.filter(group_id__in=follower_group_ids))
        parser = RiskNoticeParser(risk=risk)
        risk.notice_users = parser.parse_groups(notice_groups)
        risk.notice_group_snapshot = parser.parse_groups_snapshot(notice_groups)
        # 新链路：场景策略固化关注人；处理人快照由后续流转（update_operator）补入
        from services.web.risk.notice_target import build_target_snapshot

        operator_groups = self._get_scene_operator_groups(risk, strategy)
        risk.notice_target_snapshot = build_target_snapshot(
            processor=operator_groups,
            follower=notice_groups,
            escalation=self._get_escalation_groups(None, risk),
            risk=risk,
        )
        risk.save(update_fields=["notice_users", "notice_group_snapshot", "notice_target_snapshot"])

    def _get_scene_operator_groups(self, risk: Risk, strategy) -> List[NoticeGroup]:
        """场景策略的处理人通知组：优先命中发现规则的 processor，否则取策略的 processor_groups。"""
        processor_group_ids = list(getattr(strategy, "processor_groups", None) or [])
        if getattr(risk, "strategy_rule_id", None):
            from services.web.strategy_v2.models import StrategyRule

            rule = StrategyRule._base_manager.filter(rule_id=risk.strategy_rule_id).first()
            if rule and rule.processor:
                processor_group_ids = list(rule.processor)
        if not processor_group_ids:
            return []
        return list(NoticeGroup.objects.filter(group_id__in=processor_group_ids))

    def _get_escalation_user_group_id(self, dispatch_result, risk: Risk) -> Optional[int]:
        """解析建单时限配置里的升级用户组 ID（来自 escalation.user_group_id）。"""
        if dispatch_result is not None:
            config = getattr(dispatch_result.rule, "deadline_config", None) or {}
        elif getattr(risk, "strategy_rule_id", None):
            from services.web.strategy_v2.models import StrategyRule

            rule = StrategyRule._base_manager.filter(rule_id=risk.strategy_rule_id).first()
            config = (rule.deadline_config or {}) if rule else {}
        else:
            config = {}
        escalation = (config or {}).get("escalation") or {}
        if not (config or {}).get("enabled") or not escalation.get("enabled"):
            return None
        return escalation.get("user_group_id")

    def _get_escalation_groups(self, dispatch_result, risk: Risk) -> List[NoticeGroup]:
        """建单时的升级用户组：来自时限配置 escalation.user_group_id，固化进 notice_target_snapshot.escalation。"""
        group_id = self._get_escalation_user_group_id(dispatch_result, risk)
        if not group_id:
            return []
        return list(NoticeGroup.objects.filter(group_id=group_id))

    def _create_deadline(self, risk: Risk, dispatch_result) -> None:
        """固化时限配置到 RiskDeadlineInstance；未启用也写占位。"""
        from services.web.risk.deadline import create_deadline_instance

        config = {}
        matched_rule_id = None
        if dispatch_result is not None:
            config = getattr(dispatch_result.rule, "deadline_config", None) or {}
            matched_rule_id = dispatch_result.rule.rule_id
        elif getattr(risk, "strategy_rule_id", None):
            from services.web.strategy_v2.models import StrategyRule

            rule = StrategyRule._base_manager.filter(rule_id=risk.strategy_rule_id).first()
            if rule:
                config = rule.deadline_config or {}
                matched_rule_id = rule.rule_id
        create_deadline_instance(
            risk=risk,
            config=config,
            strategy_id=risk.strategy_id,
            matched_rule_id=matched_rule_id,
        )

    def _sync_escalation_snapshot(self, risk: Risk, dispatch_result) -> None:
        """时限实例创建后再补一次升级组快照（覆盖 escalation 仅在实例创建时确定的路径）。"""
        from services.web.risk.notice_target import sync_escalation_snapshot

        groups = self._get_escalation_groups(dispatch_result, risk)
        changed = False
        for group in groups:
            changed = sync_escalation_snapshot(risk, group) or changed
        if changed:
            risk.save(update_fields=["notice_target_snapshot"])

    def _get_strategy_scene_id(self, strategy_id) -> Optional[int]:
        """
        策略绑定的场景 ID（场景策略）。

        fail-closed：场景策略必须有且仅有一个未删除的绑定场景；
        0 个（未绑定/已删）或多于 1 个（配置异常）均返回 None，
        交由 create_risk 建单事务内的场景校验统一拒绝建单，避免静默提交无场景/错场景 Risk。
        """
        scene_ids = list(
            ResourceBindingScene.objects.filter(
                scene__is_deleted=False,
                binding__resource_type=ResourceVisibilityType.STRATEGY,
                binding__resource_id=str(strategy_id),
            )
            .values_list("scene_id", flat=True)
            .distinct()
        )
        if len(scene_ids) != 1:
            logger.error(
                "[SceneResolve] strategy %s bound to %d scenes (expected 1): %s",
                strategy_id,
                len(scene_ids),
                scene_ids,
            )
            return None
        return scene_ids[0]

    def _send_confirm_notice(self, risk: Risk, confirmer: List[str]) -> None:
        """
        PENDING_CONFIRM 阶段通知确认人，确认人接收后经确认接口流转。
        """
        if not confirmer:
            return
        try:
            resource.notice.send_notice(
                relate_type=RelateType.RISK,
                relate_id=risk.pk,
                agg_key=f"risk_confirm:{risk.risk_id}",
                msg_type=["mail"],
                receivers=confirmer,
                title=gettext("风险单待确认"),
                content=gettext("风险单[%s]等待您的确认") % risk.risk_id,
            )
        except Exception as err:  # NOCC:broad-except(通知失败不阻断主流程)
            logger.exception("[SendConfirmNoticeFailed] risk_id=%s, err=%s", risk.risk_id, err)

    def _emit_confirm_event(self, risk: Risk) -> None:
        """新链路：进入待确认时向确认人发送 confirm 事件。"""
        from apps.notice.constants import EventType
        from apps.notice.send_service import emit_notice_event
        from services.web.risk.deadline import get_current_cycle_no
        from services.web.risk.notice_target import build_notice_batches

        try:
            batches = build_notice_batches(risk, "confirmer", scene_id=risk.scene_id)
            if not batches:
                return
            emit_notice_event(
                event_type=EventType.CONFIRM.value,
                risk_id=risk.risk_id,
                scene_id=risk.scene_id or 0,
                cycle_no=get_current_cycle_no(risk.risk_id),
                batches=batches,
            )
        except Exception as err:  # NOCC:broad-except(通知失败不阻断主流程)
            logger.exception("[EmitConfirmEventFailed] risk_id=%s, err=%s", risk.risk_id, err)

    def trigger_render_task(self, risk: Risk):
        """
        触发渲染任务（统一复用 schedule_render_task 的锁与水位协调逻辑）
        """
        from services.web.risk.handlers.report import schedule_render_task

        # 待确认（after_confirm 分派）不渲染报告：确认流转后再触发
        if risk.status == RiskStatus.PENDING_CONFIRM:
            logger.info("[TriggerRender] Skip render for pending confirm risk. risk_id=%s", risk.risk_id)
            return

        # 检查触发条件：策略开启报告 + 风险开启自动生成
        if not risk.can_auto_generate_report():
            logger.info("[TriggerRender] Render disabled. risk_id=%s", risk.risk_id)
            return

        schedule_render_task(risk.risk_id)

    def parse_operator(self, operator: str) -> List[str]:
        operator = operator or ""
        return [j.strip() for i in operator.split(",") for j in i.split(";") if j]

    def parse_event_type(self, event_type: str) -> List[str]:
        event_types = [t for t in re.split(EVENT_TYPE_SPLIT_REGEX, (event_type or "")) if t]
        return event_types

    def send_risk_notice(self, risk: Risk) -> None:
        """
        发送通知给关注人

        关注人及通知方式统一按风险生成时固化的通知组快照发送，
        保证通知对象、通知方式与风险生成时一致，后续策略/规则/通知组
        的变更均不影响历史风险的通知行为。
        """

        if not risk.notice_group_snapshot:
            return
        # is_todo=False：关注人通知（非待办）。通知模板 builder 依据 agg_key 中，是否包含 "is_todo:True" 来区分"待办/关注"文案，需与 send_notice 保持格式一致。
        is_todo = False
        for snapshot in risk.notice_group_snapshot:
            resource.notice.send_notice(
                relate_type=RelateType.RISK,
                relate_id=risk.pk,
                agg_key=f"notice_group:{snapshot.get('group_id')}::strategy:{risk.strategy_id}::is_todo:{is_todo}",
                msg_type=[c.get("msg_type") for c in snapshot.get("notice_config", []) if "msg_type" in c],
                receivers=snapshot.get("group_member", []),
            )

    @classmethod
    def send_notice(cls, risk: Risk, notice_groups: Union[QuerySet, List[NoticeGroup]], is_todo: bool) -> None:
        """
        发送通知
        """

        # 发送通知
        for notice_group in notice_groups:
            resource.notice.send_notice(
                relate_type=RelateType.RISK,
                relate_id=risk.pk,
                agg_key=f"notice_group:{notice_group.group_id}::strategy:{risk.strategy_id}::is_todo:{is_todo}",
                msg_type=[c.get("msg_type") for c in notice_group.notice_config if "msg_type" in c],
                receivers=RiskNoticeParser(risk=risk).parse_group(notice_group),
            )
