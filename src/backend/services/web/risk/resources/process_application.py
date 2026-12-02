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

from django.db import transaction
from django.db.models import Case, Count, F, IntegerField, Q, Value, When
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy
from rest_framework import serializers

from apps.audit.resources import AuditMixinResource
from apps.meta.constants import OrderTypeChoices
from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.resource_types import ResourceEnum
from apps.sops.constants import SOPSTaskStatus
from services.web.risk.constants import (
    PA_RESULT_KEYWORD_LABELS,
    PA_TRIGGER_KEYWORD_LABELS,
    ApproveTicketFields,
    RiskStatus,
    TicketNodeStatus,
)
from services.web.risk.models import ProcessApplication, Risk, RiskRule, TicketNode
from services.web.risk.serializers import (
    CreateProcessApplicationsReqSerializer,
    ListAllProcessApplicationsReqSerializer,
    ListProcessApplicationsReqSerializer,
    ListRiskResponseSerializer,
    ListRuleByPAReqSerializer,
    PAExecutionRecordDetailReqSerializer,
    PAExecutionRecordDetailResponseSerializer,
    PAExecutionRecordListReqSerializer,
    PAExecutionRecordListResponseSerializer,
    ProcessApplicationsInfoSerializer,
    RiskRuleInfoSerializer,
    ToggleProcessApplicationReqSerializer,
    UpdateProcessApplicationsReqSerializer,
)
from services.web.risk.utils import (
    FAILURE_HINT_MAX_LEN,
    calc_task_duration,
    calc_task_finish_time,
    calc_task_start_time,
    extract_attempt_records,
    iter_status_nodes,
)
from services.web.scene.constants import ResourceVisibilityType
from services.web.scene.filters import (
    BindingMetadataHelper,
    CompositeScopeFilter,
    SceneScopeFilter,
)
from services.web.scene.models import ResourceBindingScene

# 终态结果：只有终态才输出 finish_time / duration；耗时计算本身也会拒绝非终态，
# 避免执行中任务因 SOPS 子节点时间兜底而提前得到耗时。
FINAL_RESULTS = ("success", "failed")


class ProcessApplicationMeta(AuditMixinResource, abc.ABC):
    tags = ["ProcessApplication"]


class ListProcessApplications(ProcessApplicationMeta):
    name = gettext_lazy("获取处理套餐列表")
    RequestSerializer = ListProcessApplicationsReqSerializer
    ResponseSerializer = ProcessApplicationsInfoSerializer
    many_response_data = True
    audit_action = ActionEnum.LIST_PA

    def perform_request(self, validated_request_data):
        # 场景过滤
        scene_id = validated_request_data.pop("scene_id", None)
        order_field = validated_request_data.pop("order_field", "-created_at")
        # 构造筛选条件
        q = Q()
        for key, val in validated_request_data.items():
            _q = Q()
            for item in val:
                _q |= Q(**{key: item})
            q &= _q
        # 场景过滤
        # 筛选数据（CompositeScopeFilter 处理 scene_id 过滤：场景级绑定 + 平台级全局可见的并集）
        process_applications = CompositeScopeFilter.filter_queryset(
            queryset=ProcessApplication.objects.filter(q),
            scene_id=scene_id,
            resource_type=ResourceVisibilityType.PROCESS_APPLICATION,
            pk_field="id",
        ).order_by("-is_enabled", order_field)
        # 规则数只统计当前场景下的最新规则。全局套餐会被多个场景看到，不能把其它场景的规则算进来。
        scene_rule_ids = ResourceBindingScene.objects.filter(
            scene_id=scene_id,
            scene__is_deleted=False,
            binding__resource_type=ResourceVisibilityType.RISK_RULE,
        ).values_list("binding__resource_id", flat=True)
        rule_map = {
            item["pa_id"]: item["count"]
            for item in RiskRule.load_latest_rules()
            .filter(pa_id__in=process_applications.values("id"), rule_id__in=list(scene_rule_ids))
            .values("pa_id")
            .annotate(count=Count("pa_id"))
            .order_by()
        }
        for pa in process_applications:
            setattr(pa, "rule_count", rule_map.get(pa.id, 0))
        return process_applications


class ListAllProcessApplications(ProcessApplicationMeta):
    name = gettext_lazy("获取所有处理套餐列表")
    RequestSerializer = ListAllProcessApplicationsReqSerializer
    audit_action = ActionEnum.LIST_PA

    def perform_request(self, validated_request_data):
        # 风险处理人不一定有处理套餐相关 action 权限，但风险单展示需要按场景加载套餐名称。
        scene_id = validated_request_data["scene_id"]
        has_execution_records = validated_request_data.get("has_execution_records")
        process_applications = ProcessApplication.objects.all()
        process_applications = CompositeScopeFilter.filter_queryset(
            queryset=process_applications,
            scene_id=scene_id,
            resource_type=ResourceVisibilityType.PROCESS_APPLICATION,
            pk_field="id",
        )
        # 按「是否有执行记录」过滤：执行记录 = action=AutoProcess 的 TicketNode（含测试单）
        if has_execution_records is not None:
            nodes = TicketNode.objects.filter(action="AutoProcess").filter(
                risk_id__in=Risk.load_authed_risks(action=ActionEnum.LIST_RISK).values("risk_id")
            )
            if nodes.filter(pa_id__isnull=True).exists():
                pa_ids = {pa.id for pa in process_applications if nodes.filter(_pa_filter_q([pa.id])).exists()}
            else:
                # 清掉 TicketNode 默认的 -timestamp 排序，避免 DISTINCT 把 timestamp 带入去重维度
                pa_ids = set(nodes.order_by().values_list("pa_id", flat=True).distinct())
            process_applications = (
                process_applications.filter(id__in=pa_ids)
                if has_execution_records
                else process_applications.exclude(id__in=pa_ids)
            )
        return [
            {"id": pa.id, "name": pa.name, "sops_template_id": pa.sops_template_id, "is_enabled": pa.is_enabled}
            for pa in process_applications
        ]


class CreateProcessApplication(ProcessApplicationMeta):
    name = gettext_lazy("创建处理套餐")
    RequestSerializer = CreateProcessApplicationsReqSerializer
    ResponseSerializer = ProcessApplicationsInfoSerializer
    audit_action = ActionEnum.CREATE_PA

    @transaction.atomic
    def perform_request(self, validated_request_data):
        scene_id = validated_request_data.pop("scene_id", None)
        pa = ProcessApplication.objects.create(**validated_request_data)
        # 创建 ResourceBinding 关联（scene_id 必传，序列化器已校验）
        BindingMetadataHelper.create_resource_binding(
            resource_id=str(pa.id),
            resource_type=ResourceVisibilityType.PROCESS_APPLICATION,
            scene_id=scene_id,
        )
        return pa


def _reject_builtin_edit(pa: ProcessApplication) -> None:
    """
    内置套餐（BKSEC 发单）禁止编辑/启停：

    参数由策略配置生成并挂在自动规则上，套餐本身不承载配置；
    修改 need_approve/sops_template_id 等会破坏发送契约。
    """
    if pa.is_builtin:
        raise serializers.ValidationError(
            gettext("内置套餐【%s】由系统维护，不支持编辑或启停；如需调整 SOPS 模板请修改 BKSEC_SOPS_TEMPLATE_ID 环境变量") % pa.name
        )


def _build_legacy_rule_q(pa_ids: list) -> Q:
    """规则链路：目标套餐当前/历史版本绑定的 (rule_id, version) 精确匹配"""
    legacy_rule_q = Q()
    for item in RiskRule.objects.filter(pa_id__in=pa_ids).exclude(rule_id__isnull=True).values("rule_id", "version"):
        if item["version"] is None:
            legacy_rule_q |= Q(rule_id=item["rule_id"], rule_version__isnull=True)
        else:
            legacy_rule_q |= Q(rule_id=item["rule_id"], rule_version=item["version"])
    # 风险无 rule_version：按规则最新版本归属（升序遍历，最后写入即最新版本）
    latest_pa = {}
    for item in RiskRule.objects.exclude(rule_id__isnull=True).order_by("version").values("rule_id", "pa_id"):
        latest_pa[item["rule_id"]] = item["pa_id"]
    for rule_id, pa_of_latest in latest_pa.items():
        if pa_of_latest in pa_ids:
            legacy_rule_q |= Q(rule_id=rule_id, rule_version__isnull=True)
    return legacy_rule_q


def _legacy_pa_filter_q(pa_ids: list) -> Q:
    """未回填记录（pa_id 为空）的套餐归属：执行快照 JSON 优先，无快照走规则链路"""
    if not pa_ids:
        return Q(pk__in=[])
    # pa_id 写入为 int，JSON 路径查询类型敏感，兼容 str（同 task_id 筛选）
    snapshot_q = Q()
    for value in pa_ids:
        snapshot_q |= Q(process_result__pa_id=value) | Q(process_result__pa_id=str(value))
    # 无快照判定：与展示的 `process_result.get("pa_id") or 兜底` 语义一致（缺失/None/0/空串）
    no_snapshot_q = Q(process_result__pa_id__isnull=True) | Q(process_result__pa_id=0) | Q(process_result__pa_id="")
    legacy_rule_q = _build_legacy_rule_q(pa_ids)
    if legacy_rule_q:
        snapshot_q |= no_snapshot_q & Q(risk_id__in=Risk.objects.filter(legacy_rule_q).values("risk_id"))
    return snapshot_q


def _pa_filter_q(pa_ids: list) -> Q:
    """套餐归属过滤条件：与展示口径一致（快照优先，无快照走规则链路兜底）

    执行记录列表筛选与「有无执行记录」判定共用本口径（单一来源，防口径漂移）：
    - 已回填记录：直接按物化列 pa_id 命中，走 action+pa_id+sops_start_time 索引
    - 未回填记录（pa_id 为空）：仍按执行时快照 process_result.pa_id 判定，覆盖手动分派 /
      测试单 / 规则改绑后的历史记录；无快照再走规则链路，按 (rule_id, rule_version)
      精确命中，风险无 rule_version 时按规则最新版本归属（与展示兜底一致）
    - 候选套餐为空时不命中任何记录。空 Q() 会被 filter 当成不过滤

    JSON 快照与规则链兜底仅作用于 pa_id 为空的行，避免全表 JSON_EXTRACT 导致慢查询。
    """
    if not pa_ids:
        return Q(pk__in=[])
    return Q(pa_id__in=pa_ids) | (Q(pa_id__isnull=True) & _legacy_pa_filter_q(pa_ids))


def _filter_execution_nodes_by_scope(nodes, pa_ids, scene_id, risk_id=""):
    """按风险所属场景和候选套餐收窄执行记录。指定了条件但没有候选套餐时返回空查询。"""
    if scene_id:
        scene_risks = Risk.objects.filter(scene_id=scene_id)
        if risk_id:
            scene_risks = scene_risks.filter(risk_id=risk_id)
        nodes = nodes.filter(risk_id__in=scene_risks.values("risk_id"))
    if not (pa_ids or scene_id):
        return nodes
    pa_queryset = ProcessApplication.objects.all()
    if pa_ids:
        pa_queryset = pa_queryset.filter(id__in=pa_ids)
    if scene_id:
        pa_queryset = CompositeScopeFilter.filter_queryset(
            queryset=pa_queryset,
            scene_id=scene_id,
            resource_type=ResourceVisibilityType.PROCESS_APPLICATION,
            pk_field="id",
        )
    pa_ids = list(pa_queryset.values_list("id", flat=True))
    if not pa_ids:
        return nodes.none()
    # 已回填记录直接走 pa_id 索引；未回填的历史行单独解析后按主键并回。
    # 若把两者写成 pa_id IN (...) OR (pa_id IS NULL AND ...)，优化器会放弃 pa_id 索引。
    if nodes.filter(pa_id__isnull=True).exists():
        legacy_ids = list(
            nodes.filter(pa_id__isnull=True).filter(_legacy_pa_filter_q(pa_ids)).values_list("id", flat=True)
        )
        if legacy_ids:
            return nodes.filter(Q(pa_id__in=pa_ids) | Q(id__in=legacy_ids))
    return nodes.filter(pa_id__in=pa_ids)


class UpdateProcessApplication(ProcessApplicationMeta):
    name = gettext_lazy("更新处理套餐")
    RequestSerializer = UpdateProcessApplicationsReqSerializer
    ResponseSerializer = ProcessApplicationsInfoSerializer
    audit_action = ActionEnum.EDIT_PA

    def perform_request(self, validated_request_data):
        pa = get_object_or_404(ProcessApplication, id=validated_request_data["id"])
        _reject_builtin_edit(pa)
        for key, val in validated_request_data.items():
            setattr(pa, key, val)
        pa.save()
        return pa


class ListRiskByPA(ProcessApplicationMeta):
    name = gettext_lazy("获取处理套餐命中的风险")
    ResponseSerializer = ListRiskResponseSerializer
    many_response_data = True
    audit_action = ActionEnum.LIST_RISK
    audit_resource_type = ResourceEnum.RISK

    def perform_request(self, validated_request_data):
        # 获取处理套餐实例
        pa = get_object_or_404(ProcessApplication, id=validated_request_data["id"])
        # 获取规则列表
        rules = RiskRule.objects.filter(pa_id=pa.id)
        # 拼接筛选条件
        q = Q()
        for rule in rules:
            q |= Q(rule_id=rule.rule_id, rule_version=rule.version)
        qs = Risk.load_authed_risks(action=ActionEnum.LIST_RISK)
        risks = Risk.annotated_queryset(qs).exclude(status=RiskStatus.CLOSED).filter(q)
        return risks


class ListRuleByPA(ProcessApplicationMeta):
    name = gettext_lazy("获取处理套餐关联的规则")
    RequestSerializer = ListRuleByPAReqSerializer
    ResponseSerializer = RiskRuleInfoSerializer
    many_response_data = True
    audit_action = ActionEnum.LIST_RULE

    @staticmethod
    def _pa_scene_id(pa_id) -> int | None:
        """套餐自身的场景绑定。全局套餐没有场景关联，返回 None。"""
        return (
            ResourceBindingScene.objects.filter(
                scene__is_deleted=False,
                binding__resource_type=ResourceVisibilityType.PROCESS_APPLICATION,
                binding__resource_id=str(pa_id),
            )
            .values_list("scene_id", flat=True)
            .first()
        )

    def perform_request(self, validated_request_data):
        # 获取处理套餐实例
        pa = get_object_or_404(ProcessApplication, id=validated_request_data["id"])
        # 获取规则列表
        order_field = validated_request_data.get("order_field", "-created_at")
        order_field = (
            f"-{order_field}" if validated_request_data.get("order_type") == OrderTypeChoices.DESC else order_field
        )
        rules = RiskRule.load_latest_rules().filter(pa_id=pa.id)
        scene_id = self._pa_scene_id(pa.id)
        if scene_id is None:
            # 全局套餐：规则仍按场景归属，只返回当前场景下挂在该套餐上的规则
            scene_id = validated_request_data.get("scene_id")
            if scene_id in (None, ""):
                raise serializers.ValidationError(gettext("全局套餐查询规则时必须指定 scene_id"))
            visible = CompositeScopeFilter.filter_queryset(
                queryset=ProcessApplication.objects.filter(id=pa.id),
                scene_id=scene_id,
                resource_type=ResourceVisibilityType.PROCESS_APPLICATION,
                pk_field="id",
            ).exists()
            if not visible:
                raise serializers.ValidationError(gettext("处理套餐[%s]在场景[%s]不可见") % (pa.id, scene_id))
            rules = SceneScopeFilter.filter_queryset(
                queryset=rules,
                scene_id=scene_id,
                resource_type=ResourceVisibilityType.RISK_RULE,
                pk_field="rule_id",
            )
        return rules.order_by("-is_enabled", order_field)


class ListPAExecutionRecords(ProcessApplicationMeta):
    """
    获取处理套餐执行记录（执行记录侧滑：套餐页看全部/单套餐，风险入口按风险ID筛选）

    数据链路：TicketNode(action=AutoProcess) → Risk(rule_id) → RiskRule(pa_id) → 套餐

    开始时间按 from、to 闭区间筛选。套餐列表两个都不传时默认近 30 天；
    带 risk_id 的风险入口不套默认。
    """

    DEFAULT_START_TIME_LOOKBACK = datetime.timedelta(days=30)

    name = gettext_lazy("获取处理套餐执行记录")
    # 分页响应：返回 {count, page, page_size, num_pages, results[]}；框架无 serializer 时直接透传 dict
    audit_action = ActionEnum.LIST_PA

    @staticmethod
    def _build_failure_hint(process_result: dict) -> str:
        """失败提示：优先读写入点已落库的文本，为空时从当前状态里兜底取首个节点错误（只读，不回源）"""
        hint = process_result.get("failure_hint") or ""
        if hint:
            return hint
        for child in iter_status_nodes(process_result.get("status") or {}):
            error_message = str(child.get("error_message") or "").strip()
            if error_message:
                return error_message[:FAILURE_HINT_MAX_LEN]
        return ""

    @staticmethod
    def _split_multi(raw: str) -> list:
        """多选参数归一化：逗号分隔拆列表，去空白，保序去重"""
        values = []
        for value in str(raw or "").split(","):
            value = value.strip()
            if value and value not in values:
                values.append(value)
        return values

    @classmethod
    def _parse_pa_ids(cls, raw) -> list:
        """套餐ID多选参数归一化：兼容单值/逗号分隔/列表，转换为整数并保序去重"""
        if isinstance(raw, (list, tuple, set)):
            values = [str(value) for value in raw]
        else:
            values = str(raw or "").split(",")
        pa_ids = []
        for value in values:
            value = value.strip()
            if not value:
                continue
            try:
                pa_id = int(value)
            except (TypeError, ValueError):
                raise serializers.ValidationError(gettext("套餐ID需为逗号分隔的整数"))
            if pa_id not in pa_ids:
                pa_ids.append(pa_id)
        return pa_ids

    @staticmethod
    def _filter_by_record_id(nodes, record_id: str):
        """执行记录 ID 精确过滤（字符串比较，与 task_id 筛选同风格）；空值不过滤"""
        return nodes.filter(id=record_id) if record_id else nodes

    @staticmethod
    def _result_state_q(value: str) -> Q:
        """归一化状态 → SOPS state 过滤条件（unknown 覆盖空状态；其他值不加条件）"""
        if value == "success":
            return Q(process_result__status__state=SOPSTaskStatus.FINISHED.value)
        if value == "failed":
            return Q(process_result__status__state__in=[s.value for s in SOPSTaskStatus.get_failed_status()])
        if value == "running":
            return Q(
                process_result__status__state__in=[
                    SOPSTaskStatus.CREATED.value,
                    SOPSTaskStatus.RUNNING.value,
                    SOPSTaskStatus.SUSPENDED.value,
                    SOPSTaskStatus.NODE_SUSPENDED.value,
                ]
            )
        if value == "unknown":
            return (
                Q(process_result__status__isnull=True)
                | Q(process_result__status__state="")
                | Q(process_result__status__state__isnull=True)
            )
        return Q()

    @staticmethod
    def _enum_keyword_q(keyword: str, labels: dict, make_q) -> Q:
        """枚举字段关键词展开：内部值全等（大小写不敏感）或 keyword 是展示词的子串

        - 只做「keyword ⊂ 展示词」单向匹配：`成功` → `执行成功`；反向（展示词 ⊂ keyword）
          会把长关键词误展开（如 `张三测试专用` 含「测试」→ 全部 trigger=test），故不支持
        - 子串命中要求 keyword 长度 >= 2，防单字噪音（如「中」误命中「执行中」）
        - 英文部分匹配（如 "aut"）不展开，交由字段 icontains 兜底
        - 未命中贡献空条件（Q()），不影响其他字段的 OR
        """
        q = Q()
        kw_lower = keyword.lower()
        for value, label in labels.items():
            hit = kw_lower == value.lower()
            if not hit and len(keyword) >= 2 and keyword in label:
                hit = True
            if hit:
                q |= make_q(value)
        return q

    @classmethod
    def _keyword_q(cls, keyword: str) -> Q:
        """全量模糊搜索：文本字段 icontains + 枚举字段按内部值/展示词展开，各条件 OR"""
        # SOPS 任务 ID（JSON 内可能为 int/str，同时兼容；icontains 对 int 兜底精确匹配）
        task_id_q = Q(process_result__task__task_id__icontains=keyword)
        try:
            task_id_q |= Q(process_result__task__task_id=int(keyword))
        except (TypeError, ValueError):
            pass
        # 套餐名兜底：快照 pa_name 缺失时展示走 pa_id/规则链路取名，
        # 故关键词命中 ProcessApplication.name 时按 _pa_filter_q 同口径反查（快照 pa_name 本身已由 icontains 覆盖）
        pa_name_values = list(ProcessApplication.objects.filter(name__icontains=keyword).values_list("id", flat=True))
        legacy_pa_name_q = Q()
        if pa_name_values:
            no_snapshot_name_q = Q(process_result__pa_name__isnull=True) | Q(process_result__pa_name="")
            legacy_pa_name_q = no_snapshot_name_q & _pa_filter_q(pa_name_values)
        return (
            Q(id__icontains=keyword)
            | Q(risk_id__icontains=keyword)
            | Q(operator__icontains=keyword)
            | Q(process_result__task_name__icontains=keyword)
            | Q(process_result__pa_name__icontains=keyword)
            | Q(process_result__failure_hint__icontains=keyword)
            | Q(process_result__trigger__icontains=keyword)
            | Q(process_result__status__state__icontains=keyword)
            | task_id_q
            | Q(
                risk_id__in=Risk.objects.filter(
                    Q(title__icontains=keyword) | Q(status__icontains=keyword) | Q(risk_level__icontains=keyword)
                ).values("risk_id")
            )
            | legacy_pa_name_q
            | cls._enum_keyword_q(keyword, PA_TRIGGER_KEYWORD_LABELS, lambda v: Q(process_result__trigger=v))
            | cls._enum_keyword_q(keyword, PA_RESULT_KEYWORD_LABELS, cls._result_state_q)
        )

    RequestSerializer = PAExecutionRecordListReqSerializer
    ResponseSerializer = PAExecutionRecordListResponseSerializer

    def perform_request(self, validated_request_data):
        record_id = (validated_request_data.get("id") or "").strip()
        pa_ids = self._parse_pa_ids(validated_request_data.get("pa_id"))
        risk_id = (validated_request_data.get("risk_id") or "").strip()
        scene_id = validated_request_data.get("scene_id")
        task_id = validated_request_data.get("task_id", "").strip()
        task_name = validated_request_data.get("task_name", "").strip()
        pa_name_values = self._split_multi(validated_request_data.get("pa_name", ""))
        trigger_values = self._split_multi(validated_request_data.get("trigger", ""))
        result_values = self._split_multi(validated_request_data.get("result", ""))
        operator = validated_request_data.get("operator", "").strip()
        order_by = validated_request_data.get("order_by", "-start_time").strip()
        page = validated_request_data.get("page", 1)
        page_size = validated_request_data.get("page_size", 20)

        # 处理套餐执行记录包含测试单（is_test 不过滤）
        nodes = TicketNode.objects.filter(action="AutoProcess")
        # 数据范围收敛（对齐风险列表口径）：仅展示调用者有权查看的风险（IAM + 本地授权）的执行记录
        nodes = nodes.filter(risk_id__in=Risk.load_authed_risks(action=ActionEnum.LIST_RISK).values("risk_id"))
        # 风险入口按风险单精确过滤。空值保持套餐列表的全量口径，并继续套近 30 天默认。
        if risk_id:
            nodes = nodes.filter(risk_id=risk_id)

        # 执行记录 ID 精确过滤（TicketNode.id 为 UUID；空值不过滤）
        nodes = self._filter_by_record_id(nodes, record_id)

        # 开始时间闭区间：from <= sops_start_time <= to。套餐列表缺省近 30 天；风险入口不套默认。
        # 先按时间收敛，再做套餐/场景过滤，避免历史空 pa_id 行在更大范围内被扫描。
        time_from = validated_request_data.get("from")
        time_to = validated_request_data.get("to")
        if not risk_id and time_from is None and time_to is None:
            time_to = timezone.now()
            time_from = time_to - self.DEFAULT_START_TIME_LOOKBACK
        if time_from is not None:
            nodes = nodes.filter(sops_start_time__gte=time_from.timestamp())
        if time_to is not None:
            nodes = nodes.filter(sops_start_time__lte=time_to.timestamp())
        # 场景先按风险所属场景收窄，再按该场景可见套餐过滤。没有候选套餐时返回空结果。
        nodes = _filter_execution_nodes_by_scope(nodes, pa_ids, scene_id, risk_id=risk_id)

        # 执行人筛选
        if operator:
            nodes = nodes.filter(operator__icontains=operator)

        # 任务名称筛选（快照字段，ORM 下沉）
        if task_name:
            nodes = nodes.filter(process_result__task_name__icontains=task_name)

        # 套餐名称筛选：按执行时名称快照匹配（与展示口径一致）；
        # 历史无快照记录按当前套餐名映射到 pa_id 兜底，保持与展示回退逻辑一致。
        if pa_name_values:
            pa_name_ids = list(ProcessApplication.objects.filter(name__in=pa_name_values).values_list("id", flat=True))
            no_snapshot_name_q = Q(process_result__pa_name__isnull=True) | Q(process_result__pa_name="")
            nodes = nodes.filter(
                Q(process_result__pa_name__in=pa_name_values) | (no_snapshot_name_q & _pa_filter_q(pa_name_ids))
            )

        # 触发方式筛选（支持多选，任一命中）
        if trigger_values:
            nodes = nodes.filter(process_result__trigger__in=trigger_values)

        # 任务 ID 筛选（JSON 内 task_id 可能为 int/str，同时兼容）
        if task_id:
            task_id_cond = Q(process_result__task__task_id=task_id)
            try:
                task_id_cond |= Q(process_result__task__task_id=int(task_id))
            except (TypeError, ValueError):
                pass
            nodes = nodes.filter(task_id_cond)

        # 状态筛选（支持多选，任一命中）：result → SOPS state 映射（state 为固定枚举字符串）
        if result_values:
            result_q = Q()
            for value in result_values:
                result_q |= self._result_state_q(value)
            nodes = nodes.filter(result_q)

        # 全量模糊搜索：逗号分词，词与词之间 AND（记录须同时命中每个词）；
        # 单个词内部仍是「全字段 OR」（见 _keyword_q）。整体上再与上方精确筛选 AND 叠加。
        # 兼容中文全角逗号：用户在中文输入法下极易输入「，」而非「,」
        keyword = validated_request_data.get("keyword", "").strip()
        for term in self._split_multi(keyword.replace("，", ",")):
            nodes = nodes.filter(self._keyword_q(term))

        # 排序
        order_field_map = {
            # start_time 为对外字段名；time 保留为兼容旧调用方的别名。
            "start_time": "sops_start_time",
            "-start_time": "-sops_start_time",
            "time": "sops_start_time",
            "-time": "-sops_start_time",
            "operator": "operator",
            "-operator": "-operator",
        }
        # 耗时排序：执行中的记录统一在前，已完成在后；不能只用 duration 是否为空判断，
        # 因为终态任务也可能算不出耗时。执行中组内按开始时间排序：
        # 正序时较早开始的在后，逆序时较早开始的在前。
        running_first = Case(
            When(status=TicketNodeStatus.RUNNING, then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        )
        # 执行中的记录不参与 duration 排序，统一按开始时间处理，避免脏 duration 影响组内顺序
        sort_duration = Case(
            When(status=TicketNodeStatus.RUNNING, then=Value(None)),
            default=F("duration"),
            output_field=IntegerField(),
        )
        duration_order_map = {
            "duration": [
                running_first,
                sort_duration.asc(nulls_last=True),
                "-timestamp",
            ],
            "-duration": [
                running_first,
                sort_duration.desc(nulls_last=True),
                "timestamp",
            ],
        }
        if order_by in duration_order_map:
            nodes = nodes.order_by(*duration_order_map[order_by])
        else:
            nodes = nodes.order_by(order_field_map.get(order_by, "-timestamp"))

        # 分页：count 先于切片（总数）；切片后仅组装当前页数据
        total = nodes.count()
        start = (page - 1) * page_size
        nodes = nodes[start : start + page_size]

        # 批量装配：风险信息 + 套餐信息
        risk_map = {
            risk["risk_id"]: risk
            for risk in Risk.objects.filter(risk_id__in=[n.risk_id for n in nodes]).values(
                "risk_id", "title", "status", "risk_level", "rule_id", "rule_version"
            )
        }
        # 规则 → 套餐映射按 (rule_id, version) 精确匹配（规则改绑会出新版本）；
        # 另记最新版本，供风险无 rule_version 的历史记录兜底
        rule_pa_map = {}
        rule_latest_pa = {}
        for item in (
            RiskRule.objects.filter(rule_id__in={r["rule_id"] for r in risk_map.values() if r["rule_id"]})
            .order_by("version")
            .values("rule_id", "version", "pa_id")
        ):
            rule_pa_map[(item["rule_id"], item["version"])] = item["pa_id"]
            rule_latest_pa[item["rule_id"]] = item["pa_id"]
        pa_name_map = {
            pa["id"]: pa["name"]
            for pa in ProcessApplication.objects.filter(id__in=set(rule_pa_map.values())).values("id", "name")
        }

        records = []
        for node in nodes:
            risk = risk_map.get(node.risk_id, {})
            process_result = node.process_result or {}
            # 套餐归属：优先取执行时快照（手动分派/规则改绑套餐均正确），历史节点无快照时按
            # (rule_id, rule_version) 精确兜底，风险无版本时按规则最新版本兜底
            pa_id_of_record = process_result.get("pa_id")
            if not pa_id_of_record:
                pa_id_of_record = rule_pa_map.get((risk.get("rule_id"), risk.get("rule_version")))
                if pa_id_of_record is None and risk.get("rule_id") and risk.get("rule_version") is None:
                    pa_id_of_record = rule_latest_pa.get(risk.get("rule_id"))
            state = (process_result.get("status") or {}).get("state", "")
            if state in SOPSTaskStatus.get_success_status():
                result = "success"
            elif state in SOPSTaskStatus.get_failed_status():
                result = "failed"
            elif state:
                result = "running"
            else:
                result = "unknown"

            task_info = process_result.get("task") or {}
            sops_task_id = str(task_info.get("task_id", "") or "")
            sops_task_url = str(task_info.get("task_url", "") or "")
            current_task_name = process_result.get("task_name") or ""
            current_pa_name = process_result.get("pa_name") or pa_name_map.get(pa_id_of_record, "")
            current_trigger = process_result.get("trigger") or ""

            records.append(
                {
                    "id": node.id,
                    "risk_id": node.risk_id,
                    "risk_title": risk.get("title") or "",
                    "risk_status": risk.get("status") or "",
                    "risk_level": risk.get("risk_level") or "",
                    "pa_id": pa_id_of_record or 0,
                    "pa_name": current_pa_name,
                    "operator": node.operator,
                    # start_time 优先取任务实际开始时间（快照），缺失退回记录创建时间；finish_time/duration 仅终态输出
                    "start_time": calc_task_start_time(process_result.get("status") or {}) or node.time,
                    "finish_time": (
                        calc_task_finish_time(process_result.get("status") or {}) if result in FINAL_RESULTS else ""
                    ),
                    "sops_task_id": sops_task_id,
                    "sops_task_url": sops_task_url,
                    "sops_state": state,
                    "result": result,
                    "task_name": current_task_name,
                    "trigger": current_trigger,
                    "duration": (
                        calc_task_duration(process_result.get("status") or {}) if result in FINAL_RESULTS else None
                    ),
                    "is_test": node.is_test,
                    "failure_hint": self._build_failure_hint(process_result) if result == "failed" else "",
                }
            )

        return {
            "count": total,
            "page": page,
            "page_size": page_size,
            "num_pages": (total + page_size - 1) // page_size,
            "results": records,
        }


class GetPAExecutionRecordDetail(ProcessApplicationMeta):
    """
    获取执行记录详情

    返回基本信息 + 参数 + 尝试记录，信息来源与执行记录列表一致（TicketNode）。
    """

    name = gettext_lazy("获取执行记录详情")
    audit_action = ActionEnum.LIST_PA

    RequestSerializer = PAExecutionRecordDetailReqSerializer
    ResponseSerializer = PAExecutionRecordDetailResponseSerializer

    def perform_request(self, validated_request_data):
        node_id = validated_request_data["id"]
        node = get_object_or_404(TicketNode, id=node_id)
        risk = Risk.objects.filter(risk_id=node.risk_id).first()
        # 数据范围收敛（对齐风险列表口径）：风险存在但调用者无权查看（IAM + 本地授权）→ 404；
        # 风险不存在（孤儿记录）维持展示，不携带任何风险数据
        if risk is not None:
            get_object_or_404(Risk.load_authed_risks(action=ActionEnum.LIST_RISK), risk_id=risk.risk_id)
        process_result = node.process_result or {}

        # 套餐信息：快照优先，历史节点无快照时按 (rule_id, rule_version) 兜底（与列表同口径）
        pa_id = process_result.get("pa_id") or 0
        pa_name = process_result.get("pa_name") or ""
        if risk and (not pa_id or not pa_name):
            rule = None
            if risk.rule_id:
                rule = RiskRule.objects.filter(rule_id=risk.rule_id, version=risk.rule_version).first()
                if not rule and risk.rule_version is None:
                    rule = RiskRule.objects.filter(rule_id=risk.rule_id).order_by("-version").first()
            if rule:
                pa = ProcessApplication.objects.filter(id=rule.pa_id).first()
                pa_id = pa_id or rule.pa_id or 0
                pa_name = pa_name or (pa.name if pa else "")

        # 状态映射
        state = (process_result.get("status") or {}).get("state", "")
        if state in SOPSTaskStatus.get_success_status():
            result = "success"
        elif state in SOPSTaskStatus.get_failed_status():
            result = "failed"
        elif state:
            result = "running"
        else:
            result = "unknown"

        # 尝试记录（从 SOPS 状态中提取每次尝试）
        status_info = process_result.get("status") or {}
        # 重试记录（RetryAutoProcess 重试前写入的快照，仅 append 不覆盖）
        retry_history = process_result.get("retry_history") or []
        # 历史被重试过的节点（累计，由重试写入侧维护）：当前 attempts 按此标记
        retried_node_ids = set(process_result.get("retried_node_ids") or [])
        attempts = extract_attempt_records(status_info, retried_node_ids=retried_node_ids)

        # 参数信息：派单时渲染出的套餐入参快照（含模板显示名）。
        # 历史节点（快照能力上线前产生）无该字段 → 返回空数组；
        # 不按当前配置回渲染，避免展示值与当时实际发出的入参不一致。
        params = process_result.get("pa_constants") or []

        return {
            # 基本信息
            "id": node.id,
            "task_name": process_result.get("task_name") or "",
            "pa_id": pa_id,
            "pa_name": pa_name,
            "trigger": process_result.get("trigger") or "",
            "operator": node.operator,
            # start_time 优先取任务实际开始时间（快照），缺失退回记录创建时间；finish_time/duration 仅终态输出
            "start_time": calc_task_start_time(status_info) or node.time,
            "finish_time": calc_task_finish_time(status_info) if result in FINAL_RESULTS else "",
            "sops_task_id": str((process_result.get("task") or {}).get("task_id", "") or ""),
            "sops_task_url": str((process_result.get("task") or {}).get("task_url", "") or ""),
            "sops_state": state,
            "result": result,
            "duration": calc_task_duration(status_info) if result in FINAL_RESULTS else None,
            "is_test": node.is_test,
            "failure_hint": ListPAExecutionRecords._build_failure_hint(process_result) if result == "failed" else "",
            # 风险单关联
            "risk_id": node.risk_id,
            "risk_title": (risk.title or "") if risk else "",
            "risk_status": (risk.status or "") if risk else "",
            "risk_level": (risk.risk_level or "") if risk else "",
            # 参数信息
            "params": params,
            # 重试记录
            "retry_count": len(retry_history),
            "retry_history": retry_history,
            # 尝试记录
            "attempts": attempts,
        }


class ToggleProcessApplication(ProcessApplicationMeta):
    name = gettext_lazy("启停处理套餐")
    RequestSerializer = ToggleProcessApplicationReqSerializer
    audit_action = ActionEnum.EDIT_PA

    def perform_request(self, validated_request_data):
        pa = get_object_or_404(ProcessApplication, id=validated_request_data["id"])
        _reject_builtin_edit(pa)
        pa.is_enabled = validated_request_data["is_enabled"]
        pa.save(update_fields=["is_enabled"])


class ApproveBuildInFields(ProcessApplicationMeta):
    name = gettext_lazy("审批内置字段")

    def perform_request(self, validated_request_data):
        return [
            {"id": getattr(ApproveTicketFields, f).key, "name": getattr(ApproveTicketFields, f).key}
            for f in dir(ApproveTicketFields)
            if not f.startswith("_") and f not in ["RISK_LEVEL", "DESCRIPTION"]
        ]
