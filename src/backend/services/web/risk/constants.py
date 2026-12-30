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

import os
from dataclasses import dataclass
from typing import List

from django.db.models import Q
from django.utils.translation import gettext_lazy

from apps.meta.models import Field
from apps.meta.utils.fields import (
    FIELD_TYPE_LONG,
    FIELD_TYPE_OBJECT,
    FIELD_TYPE_STRING,
    FIELD_TYPE_TEXT,
)
from core.choices import TextChoices, register_choices
from core.exporter.constants import ExportField
from core.sql.constants import AggregateType, FieldType
from services.web.common.constants import ScopeQueryField
from services.web.databus.constants import DEFAULT_TIME_ZONE, TRANSFER_TIME_FORMAT

BKM_ALERT_SYNC_HOURS = int(os.getenv("BKAPP_BKM_ALERT_SYNC_HOURS", 3))
BKM_ALERT_BATCH_SIZE = 100

BKAUDIT_EVENT_RT_INDEX_NAME_FORMAT = "BkAudit_Event_{result_table}"
BKAUDIT_EVENT_RT_INDEX_SET_ID = "bkaudit_event_index_set_id"

BULK_ADD_EVENT_SIZE = 500

INDEX_TIME_FORMAT = "%Y%m%d"
WRITE_INDEX_FORMAT = "write_{date}_{table_id}"

EVENT_ES_CLUSTER_ID_KEY = "EVENT_ES_CLUSTER_ID"
EVENT_DORIS_CLUSTER_ID_KEY = "EVENT_DORIS_CLUSTER_ID"
EVENT_DATA_TIME_DURATION_HOURS = int(os.getenv("BKAPP_EVENT_DATA_TIME_DURATION_HOURS", 3))
EVENT_DATA_SORT_FIELD = "dtEventTimeStamp"
EVENT_TYPE_SPLIT_REGEX = os.getenv("BKAPP_EVENT_TYPE_SPLIT_REGEX", "[,;]")
EVENT_SYNC_START_TIME_KEY = "EVENT_SYNC_START_TIME"
EVENT_ESQUERY_DELAY_TIME = int(os.getenv("BKAPP_EVENT_ESQUERY_DELAY_TIME", str(10 * 60)))  # s

# 需要考虑数据传输的限制 <5MB 避免网关报错
RISK_SYNC_BATCH_SIZE = int(os.getenv("BKAPP_RISK_SYNC_BATCH_SIZE", 1000))
RISK_SYNC_SCROLL = os.getenv("BKAPP_RISK_SYNC_SCROLL", "5m")
RISK_SYNC_START_TIME_KEY = "RISK_SYNC_START_TIME"
RISK_ESQUERY_DELAY_TIME = int(os.getenv("BKAPP_RISK_ESQUERY_DELAY_TIME", str(10 * 60)))  # s
RISK_ESQUERY_SLICE_DURATION = int(os.getenv("BKAPP_RISK_ESQUERY_SLICE_DURATION", str(60 * 60)))  # s
RISK_EVENTS_SYNC_TIME = int(os.getenv("BKAPP_RISK_EVENTS_SYNC_TIME", "2"))  # day

SECURITY_PERSON_KEY = "SECURITY_PERSON"

RISK_OPERATE_NOTICE_CONFIG_KEY = "RISK_OPERATE_NOTICE_CONFIG"
DEFAULT_RISK_OPERATE_NOTICE_CONFIG = [{"msg_type": "mail"}]

# 风险列表有些字段长度过长来给它一个限制长度
LIST_RISK_FIELD_MAX_LENGTH = int(os.getenv("BKAPP_LIST_RISK_FIELD_MAX_LENGTH", 1024))

RISK_SHOW_FIELDS = [
    "risk_id",
    "event_content",
    "raw_event_id",
    "strategy_id",
    "event_evidence",
    "event_type",
    "event_data",
    "event_time",
    "event_source",
    "operator",
]

# 风险渲染锁
RISK_RENDER_LOCK_KEY = "risk:render:lock:{risk_id}"
# 风险事件最新时间
RISK_EVENT_LATEST_TIME_KEY = "risk:event:latest:{risk_id}"
# 风险报告最近一次成功落库任务的起始水位（防止旧退避任务覆盖较新报告）
RISK_RENDER_LAST_SUCCESS_TIME_KEY = "risk:render:last_success:{risk_id}"


@dataclass
class TicketField:
    key: str
    name: str


class ApproveTicketFields:
    """
    审批单字段
    """

    TITLE = TicketField(key="title", name=gettext_lazy("标题"))
    RISK_ID = TicketField(key="risk_id", name=gettext_lazy("风险ID"))
    EVENT_CONTENT = TicketField(key="event_content", name=gettext_lazy("风险描述"))
    TAGS = TicketField(key="tags", name=gettext_lazy("标签"))
    OPERATOR = TicketField(key="operator", name=gettext_lazy("责任人"))
    RISK_LEVEL = TicketField(key="risk_level", name=gettext_lazy("风险等级"))
    PROCESS_APPLICATION_NAME_FIELD = TicketField(key="process_application_name", name=gettext_lazy("处理套餐名称"))
    DESCRIPTION = TicketField(key="description", name=gettext_lazy("说明"))
    RISK_URL = TicketField(key="risk_url", name=gettext_lazy("审计关联单据"))


class EventSourceTypeChoices(TextChoices):
    """
    事件来源类型
    """

    BKM = "bkm", gettext_lazy("BK Monitor")
    AIOPS = "aiops", gettext_lazy("BK Base AIOps")
    API = "api", gettext_lazy("API")


# 原始事件ID 备注
RAW_EVENT_ID_REMARK = gettext_lazy("系统会将原始事件ID相同的事件，关联至同一个未关闭的风险单据")

# 风险查看权只覆盖风险页的策略摘要与字段配置，不包含策略管理侧的说明和发现规则。
RISK_STRATEGY_SUMMARY_FIELDS = ("strategy_name", "strategy_type", "risk_level", "risk_hazard", "risk_guidance")
RISK_STRATEGY_FIELD_GROUPS = (
    "event_basic_field_configs",
    "event_data_field_configs",
    "event_evidence_field_configs",
    "risk_meta_field_config",
)


class EventMappingFields:
    """
    审计事件标准字段
    """

    @property
    def fields(self):
        return [
            self.EVENT_ID,
            self.EVENT_CONTENT,
            self.RAW_EVENT_ID,
            self.STRATEGY_ID,
            self.STRATEGY_RULE_ID,
            self.EVENT_EVIDENCE,
            self.EVENT_TYPE,
            self.EVENT_DATA,
            self.EVENT_TIME,
            self.EVENT_SOURCE,
            self.OPERATOR,
        ]

    @property
    def storage_fields(self):
        # 手工快照的主键仅用于存储和内部核对，不扩展公开检索和排序字段。
        return [*self.fields, self.MANUAL_EVENT_ID]

    MANUAL_EVENT_ID = Field(
        field_name="manual_event_id",
        alias_name="manual_event_id",
        description=gettext_lazy("手工事件ID"),
        field_type=FIELD_TYPE_LONG,
        option=dict(),
        is_required=False,
        is_dimension=False,
    )

    @classmethod
    def dynamic_json_fields(cls):
        """
        动态JSON字段
        """

        return [cls.EVENT_DATA, cls.EVENT_EVIDENCE]

    EVENT_ID = Field(
        field_name="event_id",
        alias_name="event_id",
        description=gettext_lazy("事件ID"),
        field_type=FIELD_TYPE_STRING,
        option=dict(),
        is_index=True,
        is_dimension=False,
    )

    EVENT_CONTENT = Field(
        field_name="event_content",
        alias_name="event_content",
        description=gettext_lazy("事件描述"),
        field_type=FIELD_TYPE_TEXT,
        is_analyzed=True,
        is_text=True,
        option=dict(),
        is_required=False,
        is_dimension=False,
    )

    RAW_EVENT_ID = Field(
        field_name="raw_event_id",
        alias_name="raw_event_id",
        description=gettext_lazy("原始事件ID"),
        field_type=FIELD_TYPE_STRING,
        option=dict(),
        is_index=True,
        is_dimension=False,
        property={
            "remark": RAW_EVENT_ID_REMARK,
        },
    )

    STRATEGY_ID = Field(
        field_name="strategy_id",
        alias_name="strategy_id",
        description=gettext_lazy("命中策略(ID)"),
        field_type=FIELD_TYPE_LONG,
        option=dict(),
        is_index=True,
        is_dimension=False,
    )

    STRATEGY_RULE_ID = Field(
        field_name="strategy_rule_id",
        alias_name="strategy_rule_id",
        description=gettext_lazy("命中发现规则(ID)"),
        field_type=FIELD_TYPE_LONG,
        option=dict(),
        is_index=True,
        is_dimension=False,
    )

    EVENT_EVIDENCE = Field(
        field_name="event_evidence",
        alias_name="event_evidence",
        description=gettext_lazy("事件证据"),
        field_type=FIELD_TYPE_OBJECT,
        is_required=False,
        is_analyzed=True,
        is_text=True,
        option={"meta_field_type": FIELD_TYPE_TEXT},  # ES 日志的字段类型为 text
        is_json=True,
        is_dimension=False,
    )

    EVENT_TYPE = Field(
        field_name="event_type",
        alias_name="event_type",
        description=gettext_lazy("事件类型"),
        field_type=FIELD_TYPE_TEXT,
        is_required=False,
        is_analyzed=True,
        is_text=True,
        option=dict(),
        is_dimension=False,
    )

    EVENT_DATA = Field(
        field_name="event_data",
        alias_name="event_data",
        description=gettext_lazy("事件拓展数据"),
        field_type=FIELD_TYPE_OBJECT,
        option={"meta_field_type": FIELD_TYPE_TEXT},  # ES 日志的字段类型为 text
        is_analyzed=True,
        is_required=False,
        is_text=True,
        is_json=True,
        is_dimension=False,
    )

    EVENT_TIME = Field(
        field_name="event_time",
        alias_name="event_time",
        description=gettext_lazy("事件发生时间"),
        field_type=FIELD_TYPE_LONG,
        option={"time_zone": DEFAULT_TIME_ZONE, "time_format": TRANSFER_TIME_FORMAT},
        is_time=True,
        is_dimension=False,
    )

    EVENT_SOURCE = Field(
        field_name="event_source",
        alias_name="event_source",
        description=gettext_lazy("事件来源"),
        field_type=FIELD_TYPE_STRING,
        option=dict(),
        is_dimension=False,
    )

    OPERATOR = Field(
        field_name="operator",
        alias_name="operator",
        description=gettext_lazy("责任人"),
        field_type=FIELD_TYPE_TEXT,
        is_text=True,
        is_analyzed=True,
        option=dict(),
        is_dimension=False,
    )


class RiskStatus(TextChoices):
    """
    后端流转状态（驱动状态机，稳定少变）

    注意：STAND_BY（录入中）已移至 RiskDisplayStatus，不参与后端流转。
    手工录入的风险以 NEW 状态入库，前端通过 display_status 展示为"录入中"。

    ```mermaid
    flowchart TB
        A("风险单产生 NEW")
        A -- "NewRisk: 配置了处理规则且需要审批" --> B("自动处理审批中 FOR_APPROVE")
        A -- "NewRisk: 配置了处理规则且无需审批" --> C("套餐处理中 AUTO_PROCESS")
        A -- "NewRisk: 未配置处理规则" --> E("人工处理 AWAIT_PROCESS")
        B -- "ForApprove: 审批通过" --> C
        B -- "ForApprove: 审批不通过" --> E
        B -- "OperateFailed: 单据异常" --> E
        C -- "AutoProcess→CloseRisk: 成功且auto_close=True" --> D("已关单 CLOSED")
        C -- "AutoProcess: 成功且auto_close=False" --> E
        C -- "AutoProcess: 执行失败" --> E
        C -- "AutoProcess→CloseRisk: 误报标记+套餐结束" --> D
        E -- "CloseRisk: 手动关单" --> D
        E -- "MisReport→CloseRisk: 标记误报" --> D
        E -- "TransOperator: 转单" --> E
        E -- "CustomProcess→ForApprove: 人工发起处理套餐(需审批)" --> B
        E -- "CustomProcess→AutoProcess: 人工发起处理套餐(无需审批)" --> C
        D -- "ReOpen: 重开单据" --> E
        D -- "ReOpenMisReport→ReOpen: 解除误报" --> E
    ```
    """

    # 新
    NEW = "new", gettext_lazy("新")

    # 待确认（二次确认）
    PENDING_CONFIRM = "pending_confirm", gettext_lazy("待确认")

    # 人工处理
    AWAIT_PROCESS = "await_deal", gettext_lazy("待处理")
    FOR_APPROVE = "for_approve", gettext_lazy("自动处理审批中")

    # 处理套餐
    AUTO_PROCESS = "auto_process", gettext_lazy("套餐处理中")

    # 关闭
    CLOSED = "closed", gettext_lazy("已关单")


class RiskDisplayStatus(TextChoices):
    """
    前端展示状态（随产品需求灵活调整）

    与 RiskStatus 的关系：
    - RiskStatus 驱动后端状态机流转，稳定少变
    - RiskDisplayStatus 用于前端展示和筛选，由 handler 基类自动从 RiskStatus 映射
    - 映射逻辑见 RiskFlowBaseHandler.DISPLAY_STATUS_MAP

    ```mermaid
    flowchart TB
        S("录入中 STAND_BY") -. "manual_synced=True" .-> A
        A("新 NEW")
        A -- "NewRisk: 未配置处理规则" --> B("待处理 AWAIT_PROCESS")
        A -- "NewRisk: 配置了处理规则且需要审批" --> D("自动处理审批中 FOR_APPROVE")
        A -- "NewRisk: 配置了处理规则且无需审批" --> E("套餐处理中 AUTO_PROCESS")
        B -- "CloseRisk: 手动关单" --> F("已关单 CLOSED")
        B -- "MisReport→CloseRisk: 标记误报" --> F
        B -- "TransOperator: 转单" --> C("处理中 PROCESSING")
        B -- "CustomProcess→ForApprove: 人工发起处理套餐(需审批)" --> D
        B -- "CustomProcess→AutoProcess: 人工发起处理套餐(无需审批)" --> E
        C -- "CloseRisk: 手动关单" --> F
        C -- "MisReport→CloseRisk: 标记误报" --> F
        C -- "TransOperator: 转单" --> C
        C -- "CustomProcess→ForApprove: 人工发起处理套餐(需审批)" --> D
        C -- "CustomProcess→AutoProcess: 人工发起处理套餐(无需审批)" --> E
        D -- "ForApprove: 审批通过" --> E
        D -- "ForApprove: 审批不通过" --> C
        D -- "OperateFailed: 单据异常" --> C
        E -- "AutoProcess→CloseRisk: 成功且auto_close=True" --> F
        E -- "AutoProcess→CloseRisk: 误报标记+套餐结束" --> F
        E -- "AutoProcess: 成功且auto_close=False" --> C
        E -- "AutoProcess: 执行失败" --> C
        F -- "ReOpen: 重开单据" --> C
        F -- "ReOpenMisReport→ReOpen: 解除误报" --> C
    ```

    注意：
    - STAND_BY 不参与后端流转，由 serializer 根据 manual_synced 标记展示
    - AWAIT_PROCESS 与 PROCESSING 均对应 RiskStatus.AWAIT_PROCESS，
      区别在于 NewRisk handler 映射为"待处理"（DISPLAY_STATUS_MAP 覆盖），
      其他 handler（默认映射）映射为"处理中"
    - MisReport 不关单的场景（套餐继续执行）：display_status 保持不变，符合预期
    """

    # 录入中
    STAND_BY = "stand_by", gettext_lazy("录入中")

    # 新
    NEW = "new", gettext_lazy("新")

    # 待确认（二次确认）
    PENDING_CONFIRM = "pending_confirm", gettext_lazy("待确认")

    # 待处理（仅 NEW → 未配置处理规则 时）
    AWAIT_PROCESS = "await_deal", gettext_lazy("待处理")

    # 处理中（其他所有进入 AWAIT_PROCESS 的路径）
    PROCESSING = "processing", gettext_lazy("处理中")

    # 自动处理审批中
    FOR_APPROVE = "for_approve", gettext_lazy("自动处理审批中")

    # 套餐处理中
    AUTO_PROCESS = "auto_process", gettext_lazy("套餐处理中")

    # 已关单
    CLOSED = "closed", gettext_lazy("已关单")


class TicketNodeStatus(TextChoices):
    """
    单据节点状态
    """

    RUNNING = "running", gettext_lazy("运行中")
    FINISHED = "finished", gettext_lazy("已完成")


class ItsmVersion(TextChoices):
    V3 = "v3", gettext_lazy("ITSM V3")
    V4 = "v4", gettext_lazy("ITSM V4")


class BkSecPushStatus(TextChoices):
    """
    BKSEC 推送状态（风险单维度，只记当前状态）

    SUCCESS 由发单插件在 BKSEC 推单成功（响应 2xx）后主动上报置位；
    FAILED 在套餐任务终态失败时置位（推单重试耗尽 → 节点失败 → 任务失败）。

    SOPS 侧无法推断该状态：发单发生在长驻的「回调 / 轮询」节点内部，节点始终 RUNNING，
    任务状态只能证明「套餐跑了」，不能证明「工单发了」。
    """

    NOT_PUSHED = "not_pushed", gettext_lazy("未推送")
    SUCCESS = "success", gettext_lazy("推送成功")
    FAILED = "failed", gettext_lazy("推送失败")


# 执行记录 keyword 全量搜索：枚举字段「内部值 → 前端中文展示词」映射（展示词与 docs/bksec_frontend_api.md 5.1 一致）
# 命中规则：keyword 等于内部值（大小写不敏感），或是展示词的子串（子串命中要求 keyword 长度 >= 2，防单字噪音）
PA_TRIGGER_KEYWORD_LABELS = {
    "auto": "自动",
    "manual": "手动",
    "test": "测试",
}
PA_RESULT_KEYWORD_LABELS = {
    "success": "执行成功",
    "failed": "执行失败",
    "running": "执行中",
}


class RiskRuleOperator(TextChoices):
    """
    风险规则匹配符
    """

    EQUAL = "=", gettext_lazy("=")
    NOT_EQUAL = "!=", gettext_lazy("!=")
    GREATER_THAN = ">", gettext_lazy(">")
    GREATER_THAN_EQUAL = ">=", gettext_lazy(">=")
    LESS_THAN = "<", gettext_lazy("<")
    LESS_THAN_EQUAL = "<=", gettext_lazy("<=")

    @classmethod
    def build_query_filter(cls, scope: List[dict]) -> Q:
        """
        {
            "scope": [
                {
                    "field": "operator",
                    "operator": "=",
                    "value": [
                        "admin"
                    ],
                    "connector": "AND",
                }
            ]
        }
        """

        q = Q()
        for _scope in scope:
            exclude, filter_format = False, "{}"
            field, operator, value, connector = (
                _scope["field"],
                _scope["operator"],
                _scope["value"],
                _scope.get("connector", "AND"),
            )
            match operator:
                case cls.EQUAL:
                    if field in [EventMappingFields.OPERATOR.field_name, EventMappingFields.EVENT_TYPE.field_name]:
                        exclude, filter_format = False, "{}__contains"
                    else:
                        exclude, filter_format = False, "{}"
                case cls.NOT_EQUAL:
                    if field in [EventMappingFields.OPERATOR.field_name, EventMappingFields.EVENT_TYPE.field_name]:
                        exclude, filter_format = True, "{}__contains"
                    else:
                        exclude, filter_format = True, "{}"
                case cls.GREATER_THAN:
                    exclude, filter_format = False, "{}__gt"
                case cls.GREATER_THAN_EQUAL:
                    exclude, filter_format = False, "{}__gte"
                case cls.LESS_THAN:
                    exclude, filter_format = False, "{}__lt"
                case cls.LESS_THAN_EQUAL:
                    exclude, filter_format = False, "{}__lte"
            _q = Q()
            filter_field = filter_format.format(field)
            for v in value:
                _q |= ~Q(**{filter_field: v}) if exclude else Q(**{filter_field: v})
            if connector.lower() == "and":
                q &= _q
            else:
                q |= _q
        return q


class RiskLabel(TextChoices):
    NORMAL = "normal", gettext_lazy("正常")
    MISREPORT = "misreport", gettext_lazy("误报")


class RiskViewType(TextChoices):
    """
    风险视图类型
    """

    ALL = "all", gettext_lazy("全部风险")
    SCENE = "scene", gettext_lazy("场景风险")
    TODO = "todo", gettext_lazy("待我处理")
    WATCH = "watch", gettext_lazy("我的关注")
    PROCESSED = "processed", gettext_lazy("处理历史")
    CONFIRM = "confirm", gettext_lazy("待我确认")


class RiskEventSubscriptionFieldCategory(TextChoices):
    """
    风险事件订阅字段所属类别
    """

    EVENT = "event", gettext_lazy("事件")
    RISK = "risk", gettext_lazy("风险")
    STRATEGY = "strategy", gettext_lazy("策略")
    STRATEGY_TAG = "strategy_tag", gettext_lazy("策略标签")


class RiskFields:
    """
    工单字段
    """

    @property
    def fields(self) -> List[Field]:
        return [
            self.RISK_ID,
            self.RISK_CONTENT,
            self.STRATEGY_ID,
            self.RAW_EVENT_ID,
            self.RISK_OPERATOR,
            self.RISK_EVIDENCE,
        ]

    RISK_ID = Field(field_name="risk_id", alias_name=gettext_lazy("风险ID"))
    RISK_CONTENT = Field(field_name="risk_content", alias_name=gettext_lazy("风险描述"))
    STRATEGY_ID = Field(field_name="strategy_id", alias_name=gettext_lazy("策略ID"))
    RAW_EVENT_ID = Field(field_name="raw_event_id", alias_name=gettext_lazy("原始事件ID"))
    RISK_OPERATOR = Field(field_name="risk_operator", alias_name=gettext_lazy("风险责任人"))
    RISK_EVIDENCE = Field(field_name="risk_evidence", alias_name=gettext_lazy("风险证据"))
    RISK_DATA = Field(field_name="risk_data", alias_name=gettext_lazy("拓展数据"))


class RiskMetaFields:
    """
    风险元信息字段（用于策略配置中的风险字段展示）
    """

    @property
    def fields(self):
        return [
            # 1 风险ID
            self.RISK_ID,
            # 2 风险等级
            self.RISK_LEVEL,
            # 3 风险类型
            self.RISK_TYPE,
            # 4 风险标签
            self.RISK_TAGS,
            # 5 风险命中策略
            self.STRATEGY_NAME,
            # 9 处理状态
            self.PROCESSING_STATUS,
            # 10 责任人
            self.RESPONSIBLE_PERSON,
            # 11 当前处理人
            self.ASSIGNED_TO,
            # 12 关注人
            self.FOLLOWERS,
            # 13 首次发现时间
            self.EVENT_TIME,
            # 14 最后发现时间
            self.EVENT_END_TIME,
            # 15 最后一次处理时间
            self.LAST_OPERATE_TIME,
            # 16 风险标记
            self.RISK_LABEL,
            # 17 处理规则
            self.PROCESSING_RULE,
            # 6 风险描述
            self.RISK_DESCRIPTION,
            # 7 风险危害
            self.RISK_HAZARD,
            # 8 处理指引
            self.RISK_GUIDANCE,
        ]

    RISK_LEVEL = Field(
        field_name="risk_level",
        alias_name="risk_level",
        description=gettext_lazy("风险等级"),
        field_type=FIELD_TYPE_STRING,
        option=dict(),
    )

    RISK_ID = Field(
        field_name="risk_id",
        alias_name="risk_id",
        description=gettext_lazy("风险ID"),
        field_type=FIELD_TYPE_STRING,
        option=dict(),
    )

    RISK_DESCRIPTION = Field(
        field_name="event_content",
        alias_name="risk_description",
        description=gettext_lazy("风险描述"),
        field_type=FIELD_TYPE_TEXT,
        is_analyzed=True,
        is_text=True,
        option=dict(),
        is_required=False,
    )

    RISK_TAGS = Field(
        field_name="risk_tags",
        alias_name="risk_tags",
        description=gettext_lazy("风险标签"),
        field_type=FIELD_TYPE_TEXT,
        is_analyzed=True,
        is_text=True,
        option=dict(),
        is_required=False,
    )

    RISK_TYPE = Field(
        field_name="event_type",
        alias_name="risk_type",
        description=gettext_lazy("风险类型"),
        field_type=FIELD_TYPE_TEXT,
        is_required=False,
        is_analyzed=True,
        is_text=True,
        option=dict(),
    )

    STRATEGY_NAME = Field(
        field_name="strategy_name",
        alias_name="strategy_name",
        description=gettext_lazy("风险命中策略"),
        field_type=FIELD_TYPE_STRING,
        option=dict(),
    )

    RISK_HAZARD = Field(
        field_name="risk_hazard",
        alias_name="risk_hazard",
        description=gettext_lazy("风险危害"),
        field_type=FIELD_TYPE_TEXT,
        is_analyzed=True,
        is_text=True,
        option=dict(),
        is_required=False,
    )

    RISK_GUIDANCE = Field(
        field_name="risk_guidance",
        alias_name="risk_guidance",
        description=gettext_lazy("处理指引"),
        field_type=FIELD_TYPE_TEXT,
        is_analyzed=True,
        is_text=True,
        option=dict(),
        is_required=False,
    )

    PROCESSING_STATUS = Field(
        field_name="status",
        alias_name="status",
        description=gettext_lazy("处理状态"),
        field_type=FIELD_TYPE_STRING,
        option=dict(),
    )

    PROCESSING_RULE = Field(
        field_name="rule_id",
        alias_name="rule_id",
        description=gettext_lazy("处理规则"),
        field_type=FIELD_TYPE_LONG,
        option=dict(),
    )

    RESPONSIBLE_PERSON = Field(
        field_name="operator",
        alias_name="operator",
        description=gettext_lazy("责任人"),
        field_type=FIELD_TYPE_TEXT,
        is_text=True,
        is_analyzed=True,
        option=dict(),
    )

    ASSIGNED_TO = Field(
        field_name="current_operator",
        alias_name="current_operator",
        description=gettext_lazy("当前处理人"),
        field_type=FIELD_TYPE_TEXT,
        is_text=True,
        is_analyzed=True,
        option=dict(),
    )

    FOLLOWERS = Field(
        field_name="notice_users",
        alias_name="notice_users",
        description=gettext_lazy("关注人"),
        field_type=FIELD_TYPE_TEXT,
        is_text=True,
        is_analyzed=True,
        option=dict(),
    )

    EVENT_TIME = Field(
        field_name="event_time",
        alias_name="event_time",
        description=gettext_lazy("首次发现时间"),
        field_type=FIELD_TYPE_LONG,
        option={"time_zone": DEFAULT_TIME_ZONE, "time_format": TRANSFER_TIME_FORMAT},
        is_time=True,
    )

    EVENT_END_TIME = Field(
        field_name="event_end_time",
        alias_name="event_end_time",
        description=gettext_lazy("最后发现时间"),
        field_type=FIELD_TYPE_LONG,
        option={"time_zone": DEFAULT_TIME_ZONE, "time_format": TRANSFER_TIME_FORMAT},
        is_time=True,
    )

    LAST_OPERATE_TIME = Field(
        field_name="last_operate_time",
        alias_name="last_operate_time",
        description=gettext_lazy("最后一次处理时间"),
        field_type=FIELD_TYPE_LONG,
        option={"time_zone": DEFAULT_TIME_ZONE, "time_format": TRANSFER_TIME_FORMAT},
        is_time=True,
    )

    RISK_LABEL = Field(
        field_name="risk_label",
        alias_name="risk_label",
        description=gettext_lazy("风险标记"),
        field_type=FIELD_TYPE_STRING,
        option=dict(),
    )


# 事件基础字段中需要映射的字段
EVENT_BASIC_MAP_FIELDS = [
    EventMappingFields.RAW_EVENT_ID,
    EventMappingFields.EVENT_SOURCE,
    EventMappingFields.OPERATOR,
]

# ES 搜索原始字段,其值不做处理
ES_SEARCH_ORIGIN_FIELDS = [
    EventMappingFields.RAW_EVENT_ID.field_name,
]

# search_all 兼容场景上下文参数，但不能把 scope 当作 ES 字段过滤
IGNORE_SEARCH_ALL_FILTER_FIELDS = {ScopeQueryField.SCOPE_TYPE, ScopeQueryField.SCOPE_ID}


class RiskExportField(TextChoices):
    """
    定义风险基础信息字段及其对应的显示名称
    """

    RISK_ID = "risk_id", gettext_lazy("风险ID")
    RISK_TITLE = "risk_title", gettext_lazy("风险标题")
    EVENT_CONTENT = "event_content", gettext_lazy("风险描述")
    RISK_TAGS = "risk_tags", gettext_lazy("风险标签")
    EVENT_TYPE = "event_type", gettext_lazy("风险类型")
    RISK_LEVEL = "risk_level", gettext_lazy("风险等级")
    STRATEGY_NAME = "strategy_name", gettext_lazy("风险命中策略")
    STRATEGY_ID = "strategy_id", gettext_lazy("风险命中策略ID")
    RAW_EVENT_ID = "raw_event_id", gettext_lazy("原始事件ID")
    EVENT_END_TIME = "event_end_time", gettext_lazy("最后发现时间")
    EVENT_TIME = "event_time", gettext_lazy("首次发现时间")
    RISK_HAZARD = "risk_hazard", gettext_lazy("风险危害")
    RISK_GUIDANCE = "risk_guidance", gettext_lazy("处理指引")
    STATUS = "status", gettext_lazy("处理状态")
    RULE_ID = "rule_id", gettext_lazy("处理规则")
    OPERATOR = "operator", gettext_lazy("责任人")
    CURRENT_OPERATOR = "current_operator", gettext_lazy("当前处理人")
    NOTICE_USERS = "notice_users", gettext_lazy("关注人")

    @classmethod
    def export_fields(cls) -> List[ExportField]:
        return [ExportField(raw_name=field.value, display_name=str(field.label)) for field in cls]


# 事件导出字段前缀
EVENT_EXPORT_FIELD_PREFIX = "event."
# 风险导出文件名模板
RISK_EXPORT_FILE_NAME_TMP = gettext_lazy("审计风险_{risk_view_type}_{datetime}.xlsx")


@register_choices("event_filter_operator")
class EventFilterOperator(TextChoices):
    """
    事件筛选操作符
    """

    EQUAL = "=", gettext_lazy("=")
    CONTAINS = "CONTAINS", gettext_lazy("包含")
    IN = "IN", gettext_lazy("IN")
    NOT_EQUAL = "!=", gettext_lazy("!=")
    NOT_CONTAINS = "NOT CONTAINS", gettext_lazy("不包含")
    NOT_IN = "NOT IN", gettext_lazy("NOT IN")
    GREATER_THAN_EQUAL = ">=", gettext_lazy(">=")
    LESS_THAN_EQUAL = "<=", gettext_lazy("<=")
    GREATER_THAN = ">", gettext_lazy(">")
    LESS_THAN = "<", gettext_lazy("<")


@register_choices("event_basic_field")
class EventBasicField(TextChoices):
    """
    事件基本信息字段（risk_event 表顶层可检索列）

    value = 字段名（event_fields 的 field_name；
    label = 产品展示名（中文(英文字段名) 样式）；
    """

    RAW_EVENT_ID = "raw_event_id", gettext_lazy("原始事件ID")
    OPERATOR = "operator", gettext_lazy("责任人")
    EVENT_TIME = "event_time", gettext_lazy("事件发生时间")
    EVENT_SOURCE = "event_source", gettext_lazy("事件来源")
    STRATEGY_ID = "strategy_id", gettext_lazy("命中策略ID")
    EVENT_CONTENT = "event_content", gettext_lazy("事件描述")
    EVENT_TYPE = "event_type", gettext_lazy("事件类型")

    @property
    def is_numeric(self) -> bool:
        """该基本字段在数据库表中是否为数值列（列模式下允许数值 CAST 比较）"""
        return self.value in self.NUMERIC_FIELDS

    @property
    def column(self) -> str:
        """对应 risk_event物理列名：event_time → dtEventTime（字符串时间列，字典序==时间序），其余同名列"""
        return "dtEventTime" if self.value == "event_time" else self.value


# 事件基本信息字段 risk_event 顶层物理列 映射（列模式 SQL 直接引用事件表列）
EVENT_BASIC_COLUMN_MAP = {field.value: field.column for field in EventBasicField}

# 数值型基本字段, 其余字段默认字符串比较
EventBasicField.NUMERIC_FIELDS = frozenset({EventBasicField.STRATEGY_ID.value})

# 事件基本信息字段的 field_type：复用 EventMappingFields 的权威定义（meta string/text/long），
# 统一到 FieldType 词表（含 timestamp）。event_time 语义为时间戳，meta 仅有 long，按约定取 FieldType.TIMESTAMP。
EVENT_BASIC_FIELD_TYPE_MAP = {
    EventBasicField.RAW_EVENT_ID.value: FieldType.STRING.value,
    EventBasicField.OPERATOR.value: FieldType.TEXT.value,
    EventBasicField.EVENT_TIME.value: FieldType.TIMESTAMP.value,
    EventBasicField.EVENT_SOURCE.value: FieldType.STRING.value,
    EventBasicField.STRATEGY_ID.value: FieldType.LONG.value,
    EventBasicField.EVENT_CONTENT.value: FieldType.TEXT.value,
    EventBasicField.EVENT_TYPE.value: FieldType.TEXT.value,
}

# 风险等级排序字段
RISK_LEVEL_ORDER_FIELD = "risk_level"


@register_choices("risk_report_status")
class RiskReportStatus(TextChoices):
    """
    风险报告状态
    """

    AUTO = "auto", gettext_lazy("自动生成")
    MANUAL = "manual", gettext_lazy("人工编辑")


class ContentQualityIssueType(TextChoices):
    """
    报告内容质量问题类型

    用于 RiskReportContentQualityEvent 的 issue_type 维度。
    """

    EMPTY = "empty", gettext_lazy("内容为空")
    TOO_SHORT = "too_short", gettext_lazy("内容过短")
    AI_ERROR = "ai_error", gettext_lazy("AI调用异常")
    AI_THINKING = "ai_thinking", gettext_lazy("AI思考中间态泄漏")
    PROVIDER_ERROR = "provider_error", gettext_lazy("Provider调用异常")
    RENDER_ERROR = "render_error", gettext_lazy("渲染失败")
    EVENT_QUERY_FAILED = "event_query_failed", gettext_lazy("事件查询失败")


# 只有内容生成类问题适合重试整份报告；模板、接口、事件查询等失败应在各自链路收敛。
RETRYABLE_CONTENT_QUALITY_ISSUE_TYPES = frozenset(
    {
        ContentQualityIssueType.EMPTY,
        ContentQualityIssueType.TOO_SHORT,
        ContentQualityIssueType.AI_THINKING,
    }
)


class ContentQualityError(Exception):
    """报告内容质量异常

    当质量检测发现问题时抛出；retryable 决定是否由报告级任务重试。
    issues 元素类型为 services.web.risk.report.quality.ContentQualityIssue
    """

    def __init__(self, issues: list):
        self.issues = issues
        self.retryable = bool(issues) and all(
            issue.issue_type in RETRYABLE_CONTENT_QUALITY_ISSUE_TYPES for issue in issues
        )
        summary = "; ".join(f"{i.issue_type}(x{i.count}): {i.detail}" for i in issues)
        super().__init__(f"报告内容质量异常: {summary}")


@register_choices("analyse_report_type")
class AnalyseReportType(TextChoices):
    """AI分析报告类型"""

    SYSTEM = "system", gettext_lazy("系统分析")
    CUSTOM = "custom", gettext_lazy("自定义分析")


@register_choices("analyse_report_status")
class AnalyseReportStatus(TextChoices):
    """AI分析报告状态"""

    GENERATING = "generating", gettext_lazy("生成中")
    SUCCESS = "success", gettext_lazy("已完成")
    FAILED = "failed", gettext_lazy("生成失败")


@register_choices("aggregation_function")
class AggregationFunction(TextChoices):
    """
    聚合函数枚举

    用于报告模板中事件变量的聚合计算。
    """

    SUM = "sum", gettext_lazy("求和")
    AVG = "avg", gettext_lazy("平均值")
    MAX = "max", gettext_lazy("最大值")
    MIN = "min", gettext_lazy("最小值")
    COUNT = "count", gettext_lazy("计数")
    COUNT_DISTINCT = "count_distinct", gettext_lazy("去重计数")
    LATEST = "latest", gettext_lazy("最新值")
    FIRST = "first", gettext_lazy("首次值")
    LIST = "list", gettext_lazy("列表")
    LIST_DISTINCT = "list_distinct", gettext_lazy("去重列表")

    @classmethod
    def get_supported_field_types(cls, agg_func: str) -> List[str]:
        """
        获取聚合函数支持的字段类型

        Args:
            agg_func: 聚合函数名称

        Returns:
            支持的字段类型列表，空列表表示支持所有类型
        """
        from api.bk_base.constants import BkBaseFieldType

        numeric_types = [
            BkBaseFieldType.INT,
            BkBaseFieldType.LONG,
            BkBaseFieldType.FLOAT,
            BkBaseFieldType.DOUBLE,
        ]
        numeric_and_timestamp_types = numeric_types + [BkBaseFieldType.TIMESTAMP]

        type_mapping = {
            cls.SUM: numeric_types,
            cls.AVG: numeric_types,
            cls.MAX: numeric_and_timestamp_types,
            cls.MIN: numeric_and_timestamp_types,
            # 以下函数支持所有类型，返回空列表
            cls.COUNT: [],
            cls.COUNT_DISTINCT: [],
            cls.LATEST: [],
            cls.FIRST: [],
            cls.LIST: [],
            cls.LIST_DISTINCT: [],
        }
        return type_mapping.get(agg_func, [])


# ===== EventProvider 相关常量 =====

# 查询失败占位符
EVENT_QUERY_FAILED = gettext_lazy("查询失败")

# AI 生成失败消息格式
AI_ERROR_PREFIX = "[AI生成失败: "
AI_ERROR_SUFFIX = "]"

# AI 正在思考占位标记（流式输出中间态泄漏到最终内容）
AI_THINKING_PATTERN = "正在思考..."

# AggregationFunction → AggregateType 映射
# first/latest 不走聚合 SQL，不在此映射
AGGREGATION_FUNCTION_TO_SQL_TYPE = {
    AggregationFunction.SUM: AggregateType.SUM,
    AggregationFunction.AVG: AggregateType.AVG,
    AggregationFunction.MAX: AggregateType.MAX,
    AggregationFunction.MIN: AggregateType.MIN,
    AggregationFunction.COUNT: AggregateType.COUNT,
    AggregationFunction.COUNT_DISTINCT: AggregateType.DISCOUNT,
    AggregationFunction.LIST: AggregateType.LIST,
    AggregationFunction.LIST_DISTINCT: AggregateType.LIST_DISTINCT,
}

# 聚合类型 → 默认字段类型映射
# sum/avg 默认 LONG，其他默认 STRING
DEFAULT_FIELD_TYPE_BY_AGGREGATE = {
    AggregationFunction.SUM: FieldType.LONG,
    AggregationFunction.AVG: FieldType.LONG,
}


@register_choices("nl2_risk_filter_log_status")
class NL2RiskFilterLogStatus(TextChoices):
    """NL2RiskFilter 查询日志状态"""

    SUCCESS = "success", gettext_lazy("成功")
    PARSE_FAILED = "parse_failed", gettext_lazy("解析失败")
    API_ERROR = "api_error", gettext_lazy("接口异常")


# fetch_instance_list 反向拉取时，对非检索大字段的截断/置 NULL 阈值（bytes）。
# 通过环境变量 FETCH_INSTANCE_LIST_FIELD_LIMIT_BYTES 覆盖，便于后续无需发版即可调整。
# 实测：123 万行中仅 <0.1% 的记录超 100KB，99.9%+ 正常数据不受影响。
FETCH_INSTANCE_LIST_LARGE_FIELD_LIMIT_BYTES = int(os.environ.get("FETCH_INSTANCE_LIST_FIELD_LIMIT_BYTES", 100 * 1024))


class RiskEventProcessResult(TextChoices):
    """风险事件建单的处理结果，作为监控指标维度"""

    CREATED = "CREATED", gettext_lazy("新增")
    UPDATED = "UPDATED", gettext_lazy("更新")
    DROPPED = "DROPPED", gettext_lazy("丢弃")
    SKIPPED = "SKIPPED", gettext_lazy("跳过")
    FAILED = "FAILED", gettext_lazy("异常")


class RiskEventDropReason(TextChoices):
    """风险事件被丢弃或处理异常的原因，作为监控指标维度

    维度取值必须固定且数量有限，不能放报错原文或事件内容。
    """

    INVALID_EVENT = "invalid_event", gettext_lazy("事件校验失败")
    RULE_MISMATCH = "rule_mismatch", gettext_lazy("规则不属于该策略")
    RULE_DELETED = "rule_deleted", gettext_lazy("规则已删除")
    WHITELIST_HIT = "whitelist_hit", gettext_lazy("命中白名单")
    EXCEPTION = "exception", gettext_lazy("处理异常")


# 事件校验失败且能定位到字段时，原因写成「前缀 + 字段名」
RISK_EVENT_INVALID_FIELD_PREFIX = "invalid_field."
# 事件里取不到策略 ID 时，指标维度的填充值
RISK_EVENT_UNKNOWN_STRATEGY = "unknown"


class BkSecTicketStatus(TextChoices):
    """风险单当前的 BKSEC 推送结果及工单办结状态。"""

    NOT_PUSHED = "not_pushed", gettext_lazy("未推送")
    PUSH_FAILED = "push_failed", gettext_lazy("推送失败")
    PUSHED_OPEN = "pushed_open", gettext_lazy("已推送-处理中")
    PUSHED_FINISHED = "pushed_finished", gettext_lazy("已推送-已办结")
    PUSHED_UNKNOWN = "pushed_unknown", gettext_lazy("已推送-存量状态未知")


# 未成功推送时忽略历史工单的办结标记；推送成功后的未知状态须与未办结区分。
_BKSEC_TICKET_STATES = {
    BkSecTicketStatus.NOT_PUSHED: (BkSecPushStatus.NOT_PUSHED, None),
    BkSecTicketStatus.PUSH_FAILED: (BkSecPushStatus.FAILED, None),
    BkSecTicketStatus.PUSHED_OPEN: (BkSecPushStatus.SUCCESS, False),
    BkSecTicketStatus.PUSHED_FINISHED: (BkSecPushStatus.SUCCESS, True),
    BkSecTicketStatus.PUSHED_UNKNOWN: (BkSecPushStatus.SUCCESS, None),
}
_BKSEC_TICKET_BY_STATE = {state: status for status, state in _BKSEC_TICKET_STATES.items()}


def resolve_bksec_ticket_status(push_status: str, ticket_finished: bool | None) -> BkSecTicketStatus:
    return _BKSEC_TICKET_BY_STATE[push_status, ticket_finished if push_status == BkSecPushStatus.SUCCESS else None]


def bksec_ticket_status_filter(status: BkSecTicketStatus) -> Q:
    push_status, finished = _BKSEC_TICKET_STATES[status]
    query = Q(bksec_push_status=push_status)
    if push_status == BkSecPushStatus.SUCCESS:
        query &= Q(bksec_ticket_finished=finished)
    return query


RISK_VIEW_TYPE_DESCRIPTIONS = {
    RiskViewType.ALL: "仅包含 IAM 授权可列出的风险，本地分派请查个人视图",
    RiskViewType.SCENE: "场景查看权限与 IAM 风险列表权限的交集，排除待确认",
    RiskViewType.TODO: "当前处理人包含本人且持有处理人票据，排除待确认",
    RiskViewType.CONFIRM: "待确认且确认人包含本人",
    RiskViewType.WATCH: "关注人包含本人且持有关注人票据，排除待确认",
    RiskViewType.PROCESSED: "本人有非测试操作记录（含记录经验）且已非当前处理人，排除待确认",
}
RISK_DISPLAY_STATUS_DESCRIPTIONS = {
    RiskDisplayStatus.STAND_BY: "手工创建后尚未同步",
    RiskDisplayStatus.NEW: "新建后尚未完成分派",
    RiskDisplayStatus.PENDING_CONFIRM: "等待确认人研判",
    RiskDisplayStatus.AWAIT_PROCESS: "等待人工处理",
    RiskDisplayStatus.PROCESSING: "已进入人工处理流程",
    RiskDisplayStatus.FOR_APPROVE: "处理套餐等待审批",
    RiskDisplayStatus.AUTO_PROCESS: "正在执行处理套餐",
    RiskDisplayStatus.CLOSED: "单据已关闭，是否误报另看风险标记",
}
RISK_LABEL_DESCRIPTIONS = {
    RiskLabel.NORMAL: "未标记为误报",
    RiskLabel.MISREPORT: "已标记为误报，单据可能尚未关闭",
}
BKSEC_TICKET_STATUS_DESCRIPTIONS = {
    BkSecTicketStatus.NOT_PUSHED: "尚未推送至 BKSEC",
    BkSecTicketStatus.PUSH_FAILED: "本次推送未成功",
    BkSecTicketStatus.PUSHED_OPEN: "已推送成功且工单未办结",
    BkSecTicketStatus.PUSHED_FINISHED: "已推送成功且工单已办结",
    BkSecTicketStatus.PUSHED_UNKNOWN: "已推送成功但无办结记录，不能推断为未办结",
}
