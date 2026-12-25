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
import uuid
from typing import List

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext, gettext_lazy
from rest_framework import serializers

from apps.meta.constants import OrderTypeChoices
from apps.meta.models import Tag
from core.exporter.report import ReportContentFormat, resolve_content_format
from core.serializers import AnyValueField, FlexibleListField, TimestampIntegerField
from core.utils.distutils import strtobool
from core.utils.time import mstimestamp_to_date_string
from services.web.common.constants import ScopeQueryField
from services.web.common.serializers import OptionalScopeQuerySerializer
from services.web.query.utils.es_search import reject_es_target_fields
from services.web.risk.constants import (
    RAW_EVENT_ID_REMARK,
    AnalyseReportStatus,
    AnalyseReportType,
    BkSecPushStatus,
    EventBasicField,
    EventFilterOperator,
    EventMappingFields,
    NL2RiskFilterLogStatus,
    RiskDisplayStatus,
    RiskLabel,
    RiskRuleOperator,
    RiskStage,
    RiskStatus,
    RiskViewType,
)
from services.web.risk.exceptions import BulkSelectionOverLimit
from services.web.risk.models import (
    AnalyseReport,
    AnalyseReportScenario,
    ManualEvent,
    NL2RiskFilterLog,
    ProcessApplication,
    Risk,
    RiskExperience,
    RiskReport,
    RiskRule,
    TicketNode,
    TicketPermission,
)
from services.web.risk.placeholder import PersonnelRef
from services.web.risk.report_config import AIVariableConfig
from services.web.scene.constants import ResourceVisibilityType
from services.web.scene.models import ResourceBindingScene, Scene
from services.web.strategy_v2.constants import RiskLevel
from services.web.strategy_v2.models import Strategy
from services.web.strategy_v2.serializers import (
    EventFieldSerializer,
    merge_select_field_type,
)
from services.web.tool.constants import DrillConfig


def get_strategy_scene_id(strategy_id: int | None) -> int | None:
    if not strategy_id:
        return None
    return (
        ResourceBindingScene.objects.filter(
            scene__is_deleted=False,
            binding__resource_type=ResourceVisibilityType.STRATEGY,
            binding__resource_id=str(strategy_id),
        )
        .values_list("scene_id", flat=True)
        .first()
    )


class CreateEventSerializer(serializers.Serializer):
    """
    生成审计事件
    """

    event_content = serializers.CharField(
        label=EventMappingFields.EVENT_CONTENT.description, default=str, allow_blank=True, allow_null=True
    )
    raw_event_id = serializers.CharField(
        label=EventMappingFields.RAW_EVENT_ID.description, default=lambda: uuid.uuid1().hex
    )
    strategy_id = serializers.IntegerField(label=EventMappingFields.STRATEGY_ID.description)
    strategy_rule_id = serializers.IntegerField(
        label=EventMappingFields.STRATEGY_RULE_ID.description, required=False, allow_null=True, default=None
    )
    event_data = serializers.JSONField(label=EventMappingFields.EVENT_DATA.description, default=dict, allow_null=True)
    event_time = serializers.IntegerField(label=EventMappingFields.EVENT_TIME.description, default=int, allow_null=True)
    event_evidence = serializers.CharField(
        label=EventMappingFields.EVENT_EVIDENCE.description, default=str, allow_null=True, allow_blank=True
    )
    event_type = serializers.CharField(
        label=EventMappingFields.EVENT_TYPE.description, default=str, allow_null=True, allow_blank=True
    )
    event_source = serializers.CharField(
        label=EventMappingFields.EVENT_SOURCE.description, default=str, allow_null=True, allow_blank=True
    )
    operator = serializers.CharField(
        label=EventMappingFields.OPERATOR.description, default=str, allow_null=True, allow_blank=True
    )

    def validate_event_data(self, event_data: dict) -> str:
        error = serializers.ValidationError(gettext("%s 不是有效的 JSON") % EventMappingFields.EVENT_DATA.field_name)
        if isinstance(event_data, str):
            try:
                event_data = json.loads(event_data)
            except Exception:
                raise error
        if not isinstance(event_data, dict):
            raise error
        return json.dumps(event_data, ensure_ascii=False)

    def validate_event_time(self, event_time: int) -> int:
        if event_time:
            return event_time
        return int(datetime.datetime.now().timestamp() * 1000)


class CreateRiskSerializer(CreateEventSerializer):
    """
    生成审计风险
    """

    dtEventTimeStamp = serializers.IntegerField(required=False)

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        if data.get("dtEventTimeStamp"):
            # 优先使用 dtEventTimeStamp 生成
            # 避免查询关联事件列表接口
            # 由于 event_time 与 dtEventTimeStamp 不一致
            # 导致关联事件为空或者不准确
            data["event_time"] = data.pop("dtEventTimeStamp")
        return data

    def validate_event_data(self, event_data: dict) -> str:
        return json.loads(super().validate_event_data(event_data))


class CreateEventAPIResponseSerializer(serializers.Serializer):
    """
    Create Event Response
    """

    event_ids = serializers.ListField(
        label=gettext_lazy("Event IDs"), child=serializers.CharField(label=gettext_lazy("Event ID"))
    )
    risk_ids = serializers.ListField(
        label=gettext_lazy("Event IDs"),
        child=serializers.CharField(label=gettext_lazy("Event ID")),
        required=False,
        allow_empty=True,
    )


class CreateEventBKMSerializer(CreateEventSerializer):
    """
    生成审计事件(带ID)
    """

    event_id = serializers.CharField(label=EventMappingFields.EVENT_ID.description)


class CreateEventAPISerializer(serializers.Serializer):
    """
    从API生成审计事件
    """

    events = CreateEventSerializer(many=True)
    gen_risk = serializers.BooleanField(label=gettext_lazy("Generate Risk"), default=False)
    risk_id = serializers.CharField(label=gettext_lazy("Risk ID"), required=False, allow_blank=True)


class ListEventRequestSerializer(serializers.Serializer):
    """
    List event
    """

    namespace = serializers.CharField(label=gettext_lazy("Namespace"), default=settings.DEFAULT_NAMESPACE)
    start_time = serializers.CharField(label=gettext_lazy("Start Time"))
    end_time = serializers.CharField(label=gettext_lazy("End Time"))
    page = serializers.IntegerField(label=gettext_lazy("Page"), min_value=1)
    page_size = serializers.IntegerField(label=gettext_lazy("Page Size"), min_value=1)
    risk_id = serializers.CharField(label=gettext_lazy("Risk ID"))

    def to_internal_value(self, data: dict) -> dict:
        reject_es_target_fields(data)
        new_data = super().to_internal_value(data)
        for key, val in data.items():
            if key not in new_data.keys() and key not in ["_request"]:
                new_data[key] = val
        return new_data


class ListEventResponseSerializer(serializers.Serializer):
    """
    List Event
    """

    page = serializers.IntegerField(label=gettext_lazy("Page"))
    num_pages = serializers.IntegerField(label=gettext_lazy("Total Pages"))
    total = serializers.IntegerField(label=gettext_lazy("Total"))
    results = serializers.ListField(label=gettext_lazy("Events"), child=serializers.JSONField())
    event_end_time = serializers.CharField(required=False, allow_null=True, label=gettext_lazy("事件结束时间"))

    def get_event_end_time(self, obj: Risk) -> str | None:
        """
        获取事件结束时间。
        如果存在毫秒/微秒，则向上取整到下一秒。
        """
        dt = obj.event_end_time

        if dt is None:
            return None

        # 核心逻辑：检查是否存在微秒
        if dt.microsecond > 0:
            # 1. 先去掉微秒 (归零)
            # 2. 再加上1秒，实现“向上取整”
            dt = dt.replace(microsecond=0) + datetime.timedelta(seconds=1)

        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, timezone.get_current_timezone())

        dt = timezone.localtime(dt)

        # 因为 SerializerMethodField 不会自动使用 settings.py 中的格式，
        # 所以我们需要在这里手动格式化为您的全局格式
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    def validate_results(self, results: List[dict]) -> List[dict]:
        for e in results:
            if e.get("dtEventTimeStamp"):
                # 优先使用 dtEventTimeStamp 生成
                # 避免查询关联事件列表接口
                # 由于 event_time 与 dtEventTimeStamp 不一致
                # 导致关联事件为空或者不准确
                e["event_time"] = e["dtEventTimeStamp"]
            try:
                e["event_time"] = mstimestamp_to_date_string(int(e["event_time"]))
            except (KeyError, TypeError, ValueError):
                e["event_time"] = ""
        return results


class RiskReportSerializer(serializers.ModelSerializer):
    """
    风险报告序列化器
    """

    class Meta:
        model = RiskReport
        fields = "__all__"


class RiskInfoSerializer(serializers.ModelSerializer):
    status = serializers.CharField(source="display_status", read_only=True)
    strategy_id = serializers.IntegerField(label=gettext_lazy("Strategy ID"))
    scene_id = serializers.SerializerMethodField()
    tags = serializers.SerializerMethodField()
    event_end_time = serializers.SerializerMethodField()
    has_report = serializers.SerializerMethodField()
    report_enabled = serializers.BooleanField(source="strategy.report_enabled", default=False, read_only=True)
    report_auto_render = serializers.BooleanField(source="strategy.report_auto_render", default=True, read_only=True)
    report = RiskReportSerializer(read_only=True)

    def get_has_report(self, obj: Risk) -> bool:
        """检查风险是否有报告"""
        return hasattr(obj, "report")

    def get_event_end_time(self, obj: Risk) -> str | None:
        """
        获取事件结束时间。
        如果存在毫秒/微秒，则向上取整到下一秒。
        """
        dt = obj.event_end_time

        if dt is None:
            return None

        # 核心逻辑：检查是否存在微秒
        if dt.microsecond > 0:
            # 1. 先去掉微秒 (归零)
            # 2. 再加上1秒，实现"向上取整"
            dt = dt.replace(microsecond=0) + datetime.timedelta(seconds=1)

        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, timezone.get_current_timezone())

        dt = timezone.localtime(dt)

        # 因为 SerializerMethodField 不会自动使用 settings.py 中的格式，
        # 所以我们需要在这里手动格式化为您的全局格式
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    def get_tags(self, obj: Risk):
        """
        获取风险标签ID列表,从策略获取
        """

        return obj.get_tag_ids()

    def get_scene_id(self, obj: Risk) -> int | None:
        # 风险场景归属已固化到 Risk.scene_id，直接读模型字段
        return obj.scene_id

    class Meta:
        model = Risk
        exclude = ["strategy", "display_status"]


class RiskInfoWithoutReportSerializer(RiskInfoSerializer):
    """风险详情序列化器，不返回风险报告内容。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields.pop("report", None)


class RiskProviderSerializer(serializers.ModelSerializer):
    strategy_id = serializers.IntegerField(label=gettext_lazy("Strategy ID"))
    last_operate_time = serializers.DateTimeField(label=gettext_lazy("Last Operate Time"))
    event_time_timestamp = TimestampIntegerField(label=gettext_lazy("Event Time Timestamp(ms)"), source="event_time")
    event_end_time_timestamp = TimestampIntegerField(
        label=gettext_lazy("Event End Time Timestamp(ms)"), source="event_end_time"
    )
    last_operate_time_timestamp = TimestampIntegerField(
        label=gettext_lazy("Last Operate Time Timestamp(ms)"), source="last_operate_time"
    )

    class Meta:
        model = Risk
        exclude = ["strategy"]


class ManualEventProviderSerializer(serializers.ModelSerializer):
    strategy_id = serializers.IntegerField(label=gettext_lazy("Strategy ID"))
    event_time_timestamp = TimestampIntegerField(label=gettext_lazy("Event Time Timestamp(ms)"), source="event_time")
    last_operate_time_timestamp = TimestampIntegerField(
        label=gettext_lazy("Last Operate Time Timestamp(ms)"), source="last_operate_time"
    )

    class Meta:
        model = ManualEvent
        exclude = ["strategy"]


class ManualEventSerializer(serializers.ModelSerializer):
    strategy_id = serializers.IntegerField(label=gettext_lazy("Strategy ID"))
    event_time_timestamp = TimestampIntegerField(label=gettext_lazy("Event Time Timestamp(ms)"), source="event_time")

    class Meta:
        model = ManualEvent
        exclude = ["strategy"]


class ListEventFieldsByStrategyRequestSerializer(serializers.Serializer):
    # 支持多个策略；不传或为空返回所有策略的字段
    strategy_ids = serializers.ListField(child=serializers.IntegerField(), required=False, allow_empty=True)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs.get("strategy_ids") and isinstance(attrs["strategy_ids"], str):
            attrs["strategy_ids"] = [int(i) for i in attrs["strategy_ids"].split(",") if i]
        return attrs


class ListEventFieldsByStrategyResponseSerializer(serializers.Serializer):
    field_name = serializers.CharField(label=gettext_lazy("字段名"))
    display_name = serializers.CharField(label=gettext_lazy("字段显示名"))
    id = serializers.CharField(label=gettext_lazy("字段ID"))
    # 增加type字段，用于区分事件基本字段和非基本字段
    type = serializers.CharField(label=gettext_lazy("事件基本字段"), required=False, allow_null=True)
    # 字段数据类型，取自 FieldType 词表；扩展字段无类型时为 null
    field_type = serializers.CharField(label=gettext_lazy("字段类型"), required=False, allow_null=True, allow_blank=True)


class RiskEventSubscriptionQuerySerializer(serializers.Serializer):
    token = serializers.CharField(label=gettext_lazy("订阅 Token"))
    start_time = serializers.IntegerField(label=gettext_lazy("开始时间(ms)"), help_text=gettext_lazy("Unix 毫秒时间戳"))
    end_time = serializers.IntegerField(label=gettext_lazy("结束时间(ms)"), help_text=gettext_lazy("Unix 毫秒时间戳"))
    page = serializers.IntegerField(label=gettext_lazy("页码"), min_value=1, default=1)
    page_size = serializers.IntegerField(label=gettext_lazy("单页数量"), min_value=1, max_value=1000, default=1000)
    raw = serializers.BooleanField(label=gettext_lazy("仅返回 SQL"), required=False, default=False)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs["start_time"] > attrs["end_time"]:
            raise serializers.ValidationError({"params_error": gettext_lazy("开始时间需小于等于结束时间")})
        return attrs


class RiskEventSubscriptionQueryResponseSerializer(serializers.Serializer):
    page = serializers.IntegerField(label=gettext_lazy("页码"))
    page_size = serializers.IntegerField(label=gettext_lazy("单页数量"))
    total = serializers.IntegerField(label=gettext_lazy("总数"))
    results = serializers.ListField(
        label=gettext_lazy("数据"),
        child=serializers.JSONField(label=gettext_lazy("订阅结果行")),
        help_text=gettext_lazy("透传 BKBase 查询结果，字段结构由订阅配置决定"),
        allow_empty=True,
    )
    query_sql = serializers.CharField(label="query_sql")
    count_sql = serializers.CharField(label="count_sql")


class EventFieldFilterItemSerializer(serializers.Serializer):
    field = serializers.CharField(label=gettext_lazy("字段名"))
    display_name = serializers.CharField(label=gettext_lazy("字段显示名"))
    operator = serializers.ChoiceField(label=gettext_lazy("操作符"), choices=EventFilterOperator.choices)
    value = AnyValueField(label=gettext_lazy("值"))
    # 增加type字段，用于区分事件基本字段和非基本字段
    type = serializers.CharField(label=gettext_lazy("事件基本字段"), required=False, allow_null=True)

    def validate(self, attrs):
        field = attrs.get("field")
        value = attrs.get("value")
        # 事件时间列（dtEventTime）为字符串时间列：值必须是 YYYY-MM-DD HH:mm:ss 字符串,拒绝数字时间戳等格式
        if field == EventBasicField.EVENT_TIME.value and value is not None and value != "":
            if parse_datetime(str(value)) is None:
                raise serializers.ValidationError(
                    gettext("event_time 的值必须为 YYYY-MM-DD HH:mm:ss 格式字符串（如 2026-08-11 10:00:00），收到：%s") % value
                )
        return attrs


class TicketPermissionProviderSerializer(serializers.ModelSerializer):
    """用于反向拉取 TicketPermission 的快照结构"""

    # 显式声明，便于在 Schema 中展示
    authorized_at = serializers.DateTimeField(label=gettext_lazy("Authorized Time"))
    authorized_at_timestamp = TimestampIntegerField(
        label=gettext_lazy("Authorized Time Timestamp(ms)"), source="authorized_at"
    )

    class Meta:
        model = TicketPermission
        fields = "__all__"


class TicketNodeProviderSerializer(serializers.ModelSerializer):
    class Meta:
        model = TicketNode
        fields = ["id", "risk_id", "operator"]


class RiskScopeQuerySerializer(OptionalScopeQuerySerializer):
    """风险域可选 scope 参数。

    - 不传 scope_type/scope_id：表示不过滤场景范围
    - 传了 scope_type：沿用 OptionalScopeQuerySerializer 的校验规则
    """


class ListRiskBaseRequestSerializer(serializers.Serializer):
    """
    List Risk
    """

    risk_id = serializers.CharField(
        label=gettext_lazy("Risk ID"),
        allow_blank=True,
        required=False,
        help_text=gettext_lazy("风险ID"),
    )
    strategy_id = serializers.CharField(
        label=gettext_lazy("Strategy ID"),
        allow_blank=True,
        required=False,
        help_text=gettext_lazy('策略ID。从"可用策略"列表匹配名称取 id 值，多个逗号拼接如 "137,169"。' "匹配规则：①完全匹配名称 > ②名称中包含用户关键词的最精确项"),
    )
    scene_id = serializers.CharField(
        label=gettext_lazy("Scene ID"),
        allow_blank=True,
        required=False,
        help_text=gettext_lazy("场景ID。用于在权限域结果内按风险所属场景筛选，多个逗号拼接如 \"1,2\"。"),
    )
    operator = serializers.CharField(
        label=gettext_lazy("Operator"),
        allow_blank=True,
        required=False,
        help_text=gettext_lazy("责任人。xxx 的风险/xxx 负责的 → operator"),
    )
    status = serializers.CharField(
        label=gettext_lazy("Risk Status"),
        allow_blank=True,
        required=False,
        help_text=gettext_lazy(
            "风险状态：stand_by(录入中) / new(新) / await_deal(待处理) / "
            "processing(处理中) / for_approve(自动处理审批中) / "
            "auto_process(套餐处理中) / closed(已关单)。"
            '\u201c待处理\u201d\u201c未处理\u201d→ await_deal（非 new）。'
            '\u53e3\u8bed映射：\u201c漏处理的\u201d\u201c遗漏的\u201d\u201c积压的\u201d\u201c没人管的\u201d → await_deal'
        ),
    )
    start_time = serializers.DateTimeField(
        label=gettext_lazy("Start Time"),
        required=False,
        help_text=gettext_lazy(
            "开始时间 ISO 8601 YYYY-MM-DDTHH:mm:ss。" "最近一周 → 7 天前 00:00:00；最近一个月 → 30 天前；今天 → 今天 00:00:00"
        ),
    )
    end_time = serializers.DateTimeField(
        label=gettext_lazy("End Time"),
        required=False,
        help_text=gettext_lazy("结束时间 ISO 8601 YYYY-MM-DDTHH:mm:ss。与 start_time 搭配，end_time 为当前时间"),
    )
    event_type = serializers.CharField(
        label=gettext_lazy("Risk Type"),
        allow_blank=True,
        required=False,
        help_text=gettext_lazy("风险类型"),
    )
    current_operator = serializers.CharField(
        label=gettext_lazy("Current Operator"),
        allow_blank=True,
        required=False,
        help_text=gettext_lazy("当前处理人。xxx 处理的/xxx 正在处理 → current_operator"),
    )
    notice_users = serializers.CharField(
        label=gettext_lazy("Notice Users"),
        allow_blank=True,
        required=False,
        help_text=gettext_lazy("通知人。通知给 xxx/xxx 关注的/xxx 订阅的 → notice_users"),
    )
    tags = serializers.CharField(
        label=gettext_lazy("Tags"),
        allow_blank=True,
        required=False,
        help_text=gettext_lazy('标签（传 id，多个逗号拼接如 "1,2"）。从"可用标签"列表匹配名称取 id 值'),
    )
    event_content = serializers.CharField(
        label=gettext_lazy("Event Content"),
        allow_blank=True,
        required=False,
        help_text=gettext_lazy("事件详情（顶层全文搜索字段，不放入 event_filters）。" "当用户意图是按事件文本内容搜索时使用，与 event_filters（结构化事件字段筛选）不同"),
    )
    risk_label = serializers.CharField(
        label=gettext_lazy("Risk Label"),
        allow_blank=True,
        required=False,
        help_text=gettext_lazy("风险标签：normal(正常) / misreport(误报)"),
    )
    risk_level = serializers.CharField(
        label=gettext_lazy("Risk Level"),
        required=False,
        allow_blank=True,
        allow_null=True,
        help_text=gettext_lazy(
            "风险等级：HIGH(高) / MIDDLE(中) / LOW(低)。"
            '口语映射：\u201c紧急的\u201d\u201c优先处理\u201d → HIGH；\u201c一般的\u201d\u201c普通的\u201d → MIDDLE'
        ),
    )
    title = serializers.CharField(
        label=gettext_lazy("Risk Title"),
        allow_blank=True,
        required=False,
        help_text=gettext_lazy(
            "风险标题（顶层字段，不放入 event_filters）。"
            '当用户用描述性短语指代风险主题（\u201c关于xxx\u201d\u201c涉及xxx\u201d\u201cxxx相关\u201d）时映射到此字段'
        ),
    )
    event_filters = EventFieldFilterItemSerializer(
        label=gettext_lazy("关联事件字段筛选"),
        many=True,
        required=False,
        help_text=gettext_lazy("关联事件字段筛选（结构见下）。" "先调用 list_event_fields_by_strategy_brief 获取可用字段，不要猜测字段名"),
    )
    sort = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        allow_empty=True,
        default=list,
        help_text=gettext_lazy(
            "多字段排序（JSON 数组，必须双引号），如 "
            '["-risk_level", "-event_time", "-risk_id"]。'
            "每个元素为字段名，前缀 - 表示倒序，无前缀为正序。"
            "数组顺序即排序优先级。"
            "可用字段：risk_level(风险等级，语义排序 LOW<MIDDLE<HIGH)、"
            "event_time(首次发现时间)、last_operate_time(最后处理时间)、"
            "risk_id(风险ID)、display_status(展示状态)、"
            "event_data.xxx(关联事件字段，⚠️ 必须同时传 event_filters 且 event_filters 中包含该字段的筛选条件，否则后端校验失败)。"
            '默认降序：用户说"按时间排序"未指定升降序时，默认 ["-event_time"]。'
            "event_data 排序限制：最多只支持单个事件字段，且会覆盖其他排序字段。"
            "⚠️ 不要使用单引号"
        ),
    )
    has_report = serializers.BooleanField(
        label=gettext_lazy("是否已生成报告"),
        required=False,
        allow_null=True,
        help_text=gettext_lazy("是否已生成报告。有报告 → true，无报告 → false"),
    )
    bksec_push_status = serializers.CharField(
        label=gettext_lazy("BKSEC Push Status"),
        allow_blank=True,
        required=False,
        help_text=gettext_lazy(
            "BKSEC 发单状态：not_pushed(未推送) / success(推送成功) / failed(推送失败)，" '多个逗号拼接如 "success,failed"。'
        ),
    )

    @staticmethod
    def _normalize_sort_to_order_fields(sort_list: list) -> list:
        """将前端 sort 列表转换为 ORM 可用的 order_fields（risk_level 直接使用快照字段排序）。"""
        order_fields = []
        for item in sort_list:
            bare = item.lstrip("-")
            if not bare:
                continue
            prefix = "-" if item.startswith("-") else ""
            order_fields.append(f"{prefix}{bare}")
        return order_fields

    @staticmethod
    def _validate_event_data_order_fields(order_fields: list, event_filters: list) -> None:
        """校验 event_data.xxx 排序字段必须在 event_filters 中存在对应筛选条件。"""
        filter_fields = {(item.get("field") or "").strip() for item in event_filters if isinstance(item, dict)}
        for field in order_fields:
            normalized = field.lstrip("-")
            if not normalized.startswith("event_data."):
                continue
            if not event_filters:
                raise serializers.ValidationError(gettext("关联事件字段排序需同时指定事件筛选条件"))
            event_field_name = normalized[len("event_data.") :].strip()
            if event_field_name and event_field_name not in filter_fields:
                raise serializers.ValidationError(gettext("关联事件字段排序需在筛选条件中包含字段：%s") % event_field_name)

    def validate_bksec_push_status(self, value: str) -> str:
        """校验 BKSEC 发单状态取值，支持逗号分隔的多值。"""
        if not value:
            return value
        invalid_values = [i for i in (v.strip() for v in value.split(",")) if i and i not in BkSecPushStatus.values]
        if invalid_values:
            raise serializers.ValidationError(gettext("BKSEC 发单状态取值非法 => %s") % ",".join(invalid_values))
        return value

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        event_filters = data.get("event_filters") or []
        order_fields = self._normalize_sort_to_order_fields(data.pop("sort", []))
        data["order_fields"] = order_fields
        self._validate_event_data_order_fields(order_fields, event_filters)
        # 时间转换
        if data.get("start_time"):
            data["event_time__gte"] = [data.pop("start_time")]
        if data.get("end_time"):
            data["event_time__lt"] = [data.pop("end_time")]
        # 字段转换
        if data.get("operator"):
            data["operator__contains"] = data.pop("operator")
        if data.get("event_type"):
            data["event_type__contains"] = data.pop("event_type")
        if data.get("current_operator"):
            data["current_operator__contains"] = data.pop("current_operator")
        if data.get("notice_users"):
            data["notice_users__contains"] = data.pop("notice_users")
        if data.get("tags"):
            data["tag_objs__in"] = data.pop("tags")
        if data.get("event_content"):
            data["event_content__contains"] = data.pop("event_content")
        if data.get("title"):
            data["title__contains"] = data.pop("title")
        event_filters = event_filters or []
        data["event_filters"] = event_filters
        data["use_bkbase"] = bool(event_filters)
        # 将前端传入的 status 映射到 display_status 进行筛选
        if data.get("status"):
            data["display_status"] = data.pop("status")
        # 将逗号分隔的字符串参数拆分为列表
        for key, val in attrs.items():
            if key in [
                ScopeQueryField.SCOPE_TYPE,
                ScopeQueryField.SCOPE_ID,
                "event_time__gte",
                "event_time__lt",
                "use_bkbase",
                "event_filters",
                "order_fields",
                "has_report",
            ]:
                continue
            if key in ["tag_objs__in"]:
                data[key] = [int(i) for i in val.split(",") if i]
                continue
            data[key] = [i for i in val.split(",") if i]
        return data


class ListRiskRequestSerializer(ListRiskBaseRequestSerializer, RiskScopeQuerySerializer):
    ...


class ListRiskAPIGWRequestSerializer(ListRiskRequestSerializer):
    """
    APIGW 获取风险列表 - 继承 ListRiskRequestSerializer，逻辑完全一致，仅鉴权方式不同（App 鉴权替代 IAM 用户鉴权）
    分页由 DRF 分页器统一处理（通过 URL 参数 page/page_size）
    """

    with_detail = serializers.BooleanField(label=gettext_lazy("是否返回风险单详情"), required=False, default=False)

    def validate(self, attrs):
        # 先取出 with_detail，避免父类 validate 循环中对布尔值调用 split() 报错
        with_detail = attrs.pop("with_detail", False)
        data = super().validate(attrs)
        data["with_detail"] = with_detail
        return data


class ListRiskMetaRequestSerializer(RiskScopeQuerySerializer):
    risk_view_type = serializers.ChoiceField(
        label=gettext_lazy("Risk View Type"), required=False, choices=RiskViewType.choices
    )
    start_time = serializers.DateTimeField(label=gettext_lazy("Start Time"), required=False)
    end_time = serializers.DateTimeField(label=gettext_lazy("End Time"), required=False)

    def validate(self, attrs):
        # 校验
        data = super().validate(attrs)
        # 时间转换
        if data.get("start_time"):
            data["event_time__gte"] = [data.pop("start_time")]
        if data.get("end_time"):
            data["event_time__lt"] = [data.pop("end_time")]
        return data


class ListRiskTagsRespSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(label=gettext_lazy("Tag ID"), source="tag_id")
    name = serializers.CharField(label=gettext_lazy("Tag Name"), source="tag_name")

    class Meta:
        model = Tag
        fields = ["id", "name"]


class ListRiskStrategyRespSerializer(serializers.ModelSerializer):
    label = serializers.CharField(label=gettext_lazy("Label"), source="strategy_name")
    value = serializers.IntegerField(label=gettext_lazy("Value"), source="strategy_id")

    class Meta:
        model = Strategy
        fields = ["label", "value"]


class ListRiskScenesRespSerializer(serializers.ModelSerializer):
    id = serializers.IntegerField(label=gettext_lazy("Scene ID"), source="scene_id")
    name = serializers.CharField(label=gettext_lazy("Scene Name"))

    class Meta:
        model = Scene
        fields = ["id", "name"]


class PAExecutionRecordInfoSerializer(serializers.Serializer):
    """
    处理套餐执行记录条目（与 ListPAExecutionRecords 返回的 results 元素同形）
    """

    id = serializers.CharField(label=gettext_lazy("节点ID"), help_text=gettext_lazy("TicketNode.id（UUID）"))
    risk_id = serializers.CharField(label=gettext_lazy("风险ID"))
    risk_title = serializers.CharField(label=gettext_lazy("风险标题"), allow_blank=True)
    risk_status = serializers.CharField(label=gettext_lazy("风险状态"), allow_blank=True)
    risk_level = serializers.CharField(label=gettext_lazy("风险等级"), allow_blank=True)
    pa_id = serializers.IntegerField(label=gettext_lazy("套餐ID"))
    pa_name = serializers.CharField(label=gettext_lazy("套餐名称"), allow_blank=True)
    operator = serializers.CharField(
        label=gettext_lazy("执行人"),
        allow_blank=True,
        help_text=gettext_lazy("最新操作人（重试后为最后一次重试的人）；各轮现场的执行人见 retry_history 对应快照"),
    )
    start_time = serializers.CharField(label=gettext_lazy("开始时间"), allow_blank=True)
    finish_time = serializers.CharField(label=gettext_lazy("结束时间"), allow_blank=True)
    sops_task_id = serializers.CharField(label=gettext_lazy("SOPS任务ID"), allow_blank=True)
    sops_task_url = serializers.CharField(label=gettext_lazy("SOPS任务链接"), allow_blank=True)
    sops_state = serializers.CharField(label=gettext_lazy("SOPS任务状态"), allow_blank=True)
    result = serializers.ChoiceField(label=gettext_lazy("执行结果"), choices=["success", "failed", "running", "unknown"])
    task_name = serializers.CharField(label=gettext_lazy("任务名称"), allow_blank=True)
    trigger = serializers.ChoiceField(
        label=gettext_lazy("触发方式"), choices=["", "auto", "manual", "approve", "test"], allow_blank=True
    )
    duration = serializers.IntegerField(label=gettext_lazy("耗时(秒)"), allow_null=True)
    is_test = serializers.BooleanField(label=gettext_lazy("是否测试单"))
    failure_hint = serializers.CharField(label=gettext_lazy("失败提示"), allow_blank=True)


class PAExecutionRecordListResponseSerializer(serializers.Serializer):
    """处理套餐执行记录列表响应（手工分页结构，与 ListPAExecutionRecords 返回同形）"""

    count = serializers.IntegerField(label=gettext_lazy("总数"))
    page = serializers.IntegerField(label=gettext_lazy("页码"))
    page_size = serializers.IntegerField(label=gettext_lazy("单页数量"))
    num_pages = serializers.IntegerField(label=gettext_lazy("总页数"))
    results = PAExecutionRecordInfoSerializer(many=True, label=gettext_lazy("执行记录"))


class PAExecutionRecordDetailResponseSerializer(serializers.Serializer):
    """处理套餐执行记录详情响应（与 GetPAExecutionRecordDetail 返回同形）"""

    id = serializers.CharField(label=gettext_lazy("节点ID"))
    task_name = serializers.CharField(label=gettext_lazy("任务名称"), allow_blank=True)
    pa_id = serializers.IntegerField(label=gettext_lazy("套餐ID"))
    pa_name = serializers.CharField(label=gettext_lazy("套餐名称"), allow_blank=True)
    trigger = serializers.CharField(label=gettext_lazy("触发方式"), allow_blank=True)
    operator = serializers.CharField(
        label=gettext_lazy("执行人"),
        allow_blank=True,
        help_text=gettext_lazy("最新操作人（重试后为最后一次重试的人）；各轮现场的执行人见 retry_history 对应快照"),
    )
    start_time = serializers.CharField(label=gettext_lazy("开始时间"), allow_blank=True)
    finish_time = serializers.CharField(label=gettext_lazy("结束时间"), allow_blank=True)
    sops_task_id = serializers.CharField(label=gettext_lazy("SOPS任务ID"), allow_blank=True)
    sops_task_url = serializers.CharField(label=gettext_lazy("SOPS任务链接"), allow_blank=True)
    sops_state = serializers.CharField(label=gettext_lazy("SOPS任务状态"), allow_blank=True)
    result = serializers.ChoiceField(label=gettext_lazy("执行结果"), choices=["success", "failed", "running", "unknown"])
    duration = serializers.IntegerField(label=gettext_lazy("耗时(秒)"), allow_null=True)
    is_test = serializers.BooleanField(label=gettext_lazy("是否测试单"))
    failure_hint = serializers.CharField(label=gettext_lazy("失败提示"), allow_blank=True)
    risk_id = serializers.CharField(label=gettext_lazy("风险ID"))
    risk_title = serializers.CharField(label=gettext_lazy("风险标题"), allow_blank=True)
    risk_status = serializers.CharField(label=gettext_lazy("风险状态"), allow_blank=True)
    risk_level = serializers.CharField(label=gettext_lazy("风险等级"), allow_blank=True)
    params = serializers.JSONField(
        label=gettext_lazy("套餐入参"),
        help_text=gettext_lazy(
            "派单时渲染出的套餐入参快照 [{key, name, value}]：key 为 SOPS 常量 key，name 为模板显示名，" "value 为实际发出的值。快照上线前产生的历史记录返回空数组"
        ),
    )
    retry_count = serializers.IntegerField(label=gettext_lazy("重试次数"))
    retry_history = serializers.JSONField(
        label=gettext_lazy("重试记录"),
        help_text=gettext_lazy(
            "重试前全量快照[{state, operator, attempts}]：state 为该轮的任务级状态（与 sops_state 同口径，"
            "在 state 被乐观改为执行中之前固化），attempts 中此前已被重试过的节点 retried=True；"
            "operator 为该轮现场的实际执行人（首条为记录发起人，第 i 条为第 i 次重试的操作人）"
        ),
    )
    attempts = serializers.JSONField(
        label=gettext_lazy("尝试记录"),
        help_text=gettext_lazy("当前全量节点状态（逐节点执行与错误），历史被重试过的节点 retried=True"),
    )


class ListBkSecProjectsReqSerializer(serializers.Serializer):
    """查询 BKSEC 项目及风险类型（策略页下拉，一次返回两级）"""

    name__icontains = serializers.CharField(
        label=gettext_lazy("名称模糊搜索"),
        required=False,
        allow_blank=True,
        help_text=gettext_lazy("项目名命中与风险类型名命中取并集：项目名命中返回该项目及全部风险类型；" "仅风险类型名命中返回所属项目（保留项目名）及命中的风险类型；都不命中则不返回该项目"),
    )
    is_formal = serializers.CharField(label=gettext_lazy("是否正式"), required=False, allow_blank=True)


class PreviewTicketReqSerializer(serializers.Serializer):
    """预览工单（按 BKSEC 配置 + 样例风险单渲染，不实际发送）

    手动发单场景可不传 bksec_config，由服务端按风险所属策略反查已保存配置。
    """

    bksec_config = serializers.DictField(label=gettext_lazy("BKSEC工单配置"), required=False, allow_null=True, default=None)
    risk_id = serializers.CharField(label=gettext_lazy("样例风险单ID"), required=True)


class SendTestTicketReqSerializer(serializers.Serializer):
    """发送测试工单（经 SOPS 真实通道，仅发给指定接收人）"""

    test_receivers = serializers.ListField(
        label=gettext_lazy("测试接收人"),
        child=serializers.CharField(allow_blank=True),
        required=True,
        allow_empty=True,
    )
    # 测试发送必须指定样例风险单：不传则所有 {{ risk.xxx }} 渲染为空，测试单大量字段为空、失去验证意义
    risk_id = serializers.CharField(label=gettext_lazy("样例风险单ID"), required=True)
    bksec_config = serializers.DictField(label=gettext_lazy("BKSEC工单配置"), required=True)

    def validate_test_receivers(self, value):
        # ListField(required=True) 仍接受 [] 和 ["  "]。空接收人不能进入测试发送。
        receivers = [str(item or "").strip() for item in value or []]
        receivers = [item for item in receivers if item]
        if not receivers:
            raise serializers.ValidationError(gettext_lazy("至少指定一个测试接收人"))
        return receivers


class GetTaskStatusReqSerializer(serializers.Serializer):
    """查询测试任务状态（task_id 会话内轮询 / risk_id 刷新后恢复，二选一）"""

    task_id = serializers.CharField(label=gettext_lazy("SOPS任务ID"), required=False, allow_blank=True)
    risk_id = serializers.CharField(label=gettext_lazy("风险ID"), required=False, allow_blank=True)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if not attrs.get("task_id") and not attrs.get("risk_id"):
            raise serializers.ValidationError(gettext_lazy("task_id 与 risk_id 至少传一个"))
        return attrs


class ReportBkSecTicketSentReqSerializer(serializers.Serializer):
    """BKSEC 推送成功上报（发单插件在 BKSEC 推单返回 2xx 那一刻调用）"""

    risk_id = serializers.CharField(label=gettext_lazy("风险ID"), required=True)
    event_id = serializers.CharField(
        label=gettext_lazy("BKSEC事件ID"),
        required=False,
        allow_blank=True,
        allow_null=True,
        help_text=gettext_lazy("WeSec 侧生成的事件 ID（非工单号），用于排查"),
    )
    trace_id = serializers.CharField(
        label=gettext_lazy("发单TraceID"),
        required=False,
        allow_blank=True,
        allow_null=True,
        help_text=gettext_lazy("仅用于日志排查"),
    )
    stage = serializers.ChoiceField(
        label=gettext_lazy("上报阶段"),
        choices=[("sent", "推送成功"), ("unfinished", "工单未办结"), ("finished", "工单办结")],
        required=False,
        default="sent",
        help_text=gettext_lazy("sent=推单成功（默认）；finished=WeSec 工单已办结"),
    )


class ReportBkSecTicketSentResponseSerializer(serializers.Serializer):
    """BKSEC 推送上报结果"""

    risk_id = serializers.CharField(label=gettext_lazy("风险ID"))
    push_status = serializers.CharField(label=gettext_lazy("推送状态"))
    ticket_finished = serializers.BooleanField(
        label=gettext_lazy("工单是否已办结"), required=False, allow_null=True, default=None
    )
    updated = serializers.BooleanField(label=gettext_lazy("是否实际更新"), help_text=gettext_lazy("False 表示状态未变化"))


class _OptionalDateTimeField(serializers.DateTimeField):
    """可选时间：空串视为未传，接受列表展示格式和 ISO 8601。"""

    def to_internal_value(self, value):
        if value in ("", None):
            return None
        return super().to_internal_value(value)


def _execution_record_range_field(label, help_text):
    return _OptionalDateTimeField(
        label=label,
        required=False,
        allow_null=True,
        default=None,
        input_formats=["%Y-%m-%d %H:%M:%S", "iso-8601"],
        help_text=help_text,
    )


class PAExecutionRecordListReqSerializer(serializers.Serializer):
    """处理套餐执行记录列表筛选参数"""

    id = serializers.CharField(
        label=gettext_lazy("执行记录ID"),
        required=False,
        allow_blank=True,
        help_text=gettext_lazy(
            "按执行记录唯一 ID（TicketNode.id，即响应中的 id 字段）精确过滤，留空不过滤；" "注意与 task_id（SOPS 任务 ID，响应中的 sops_task_id）区分"
        ),
    )
    keyword = serializers.CharField(
        label=gettext_lazy("搜索关键词"),
        required=False,
        allow_blank=True,
        help_text=gettext_lazy(
            "全量模糊搜索：逗号分隔多个关键词，词之间为「且」（记录须同时命中每个词），"
            "单个词内部为「或」——命中下列任一字段即算命中：执行记录ID、任务ID、任务名称、套餐名称、"
            "执行人、风险ID、风险标题/状态/等级、失败提示、触发方式、执行状态；"
            "触发方式/执行状态支持中文展示词（自动/手动/测试、执行成功/执行失败/执行中）"
        ),
    )
    pa_id = serializers.CharField(
        label=gettext_lazy("套餐ID"),
        required=False,
        allow_blank=True,
        allow_null=True,
        help_text=gettext_lazy("支持多选，逗号分隔（如 1,2），任一命中即返回"),
    )
    risk_id = serializers.CharField(label=gettext_lazy("风险ID"), required=False, allow_blank=True, allow_null=True)
    scene_id = serializers.IntegerField(label=gettext_lazy("场景ID"), required=False, allow_null=True)
    task_id = serializers.CharField(label=gettext_lazy("任务ID"), required=False, allow_blank=True)
    task_name = serializers.CharField(label=gettext_lazy("任务名称"), required=False, allow_blank=True)
    pa_name = serializers.CharField(
        label=gettext_lazy("套餐名称"),
        required=False,
        allow_blank=True,
        help_text=gettext_lazy("精确匹配，支持多选，逗号分隔（如 套餐A,套餐B），任一命中即返回"),
    )
    trigger = serializers.CharField(
        label=gettext_lazy("触发方式"),
        required=False,
        allow_blank=True,
        help_text=gettext_lazy("支持多选，逗号分隔（如 auto,test），任一命中即返回"),
    )
    result = serializers.CharField(
        label=gettext_lazy("状态"),
        required=False,
        allow_blank=True,
        help_text=gettext_lazy("支持多选，逗号分隔（如 failed,running），任一命中即返回"),
    )
    operator = serializers.CharField(label=gettext_lazy("执行人"), required=False, allow_blank=True)
    to = _execution_record_range_field(
        gettext_lazy("开始时间范围终点"),
        gettext_lazy("闭区间终点，格式 YYYY-MM-DD HH:MM:SS。筛选 start_time <= to"),
    )
    order_by = serializers.CharField(
        label=gettext_lazy("排序字段"), required=False, allow_blank=True, default="-start_time"
    )
    page = serializers.IntegerField(label=gettext_lazy("页码"), required=False, min_value=1, default=1)
    page_size = serializers.IntegerField(
        label=gettext_lazy("单页数量"), required=False, min_value=1, max_value=200, default=20
    )

    def validate(self, attrs):
        time_from = attrs.get("from")
        time_to = attrs.get("to")
        if time_from is not None and time_to is not None and time_from > time_to:
            raise serializers.ValidationError(gettext("from 不能晚于 to"))
        return attrs

    def validate_pa_id(self, value):
        for item in str(value or "").split(","):
            item = item.strip()
            if not item:
                continue
            try:
                int(item)
            except (TypeError, ValueError):
                raise serializers.ValidationError(gettext("套餐ID需为逗号分隔的整数"))
        return value


# from 是 Python 关键字，不能写成类属性，对外参数名仍然是 from。
PAExecutionRecordListReqSerializer._declared_fields["from"] = _execution_record_range_field(
    gettext_lazy("开始时间范围起点"),
    gettext_lazy("闭区间起点，格式 YYYY-MM-DD HH:MM:SS。筛选 start_time >= from；与 to 都不传时套餐列表默认近 30 天"),
)


class PAExecutionRecordDetailReqSerializer(serializers.Serializer):
    """处理套餐执行记录详情参数"""

    id = serializers.CharField(label=gettext_lazy("执行记录ID"), required=True)


class ListBkSecRiskTypesResponseSerializer(serializers.Serializer):
    """BKSEC 风险类型条目（ListBkSecProjects.risk_types 的元素）"""

    risk_type_id = serializers.CharField(label=gettext_lazy("风险类型ID"))
    risk_type_name = serializers.CharField(label=gettext_lazy("风险类型名称"), allow_blank=True)
    is_formal = serializers.BooleanField(label=gettext_lazy("是否正式"))
    fields = serializers.JSONField(
        label=gettext_lazy("工单字段Schema"), help_text=gettext_lazy("[{key,name,required,type}]")
    )


class ListBkSecProjectsResponseSerializer(serializers.Serializer):
    """BKSEC 项目及其风险类型（ListBkSecProjects 返回元素）"""

    id = serializers.CharField(label=gettext_lazy("项目ID"))
    name = serializers.CharField(label=gettext_lazy("项目名称"), allow_blank=True)
    risk_types = ListBkSecRiskTypesResponseSerializer(many=True, label=gettext_lazy("风险类型列表"))


class PreviewTicketResponseSerializer(serializers.Serializer):
    """工单预览响应（ticket 动态体以 JSONField 透传）"""

    risk_type_id = serializers.CharField(label=gettext_lazy("风险类型ID"), allow_blank=True)
    risk_type_name = serializers.CharField(label=gettext_lazy("风险类型名称"), allow_blank=True)
    has_sample_risk = serializers.BooleanField(label=gettext_lazy("是否有样例风险单"))
    ticket = serializers.JSONField(label=gettext_lazy("工单报文"))
    warnings = serializers.JSONField(label=gettext_lazy("告警"))


class SendTestTicketResponseSerializer(serializers.Serializer):
    """发送测试工单响应（SOPS 任务信息与渲染后的插件入参）"""

    task = serializers.JSONField(label=gettext_lazy("SOPS任务信息"))
    constants = serializers.JSONField(label=gettext_lazy("插件入参常量"))


class ListRiskResponseListSerializer(serializers.ListSerializer):
    """列表响应一次性批量计算 BKSEC 运行中任务，避免逐行查询。"""

    def to_representation(self, data):
        risks = list(data) if not isinstance(data, list) else data
        risk_ids = [getattr(risk, "risk_id", None) for risk in risks]
        from services.web.risk.bksec.service import running_bksec_dispatch_risk_ids

        self.child.context["_bksec_running_risk_ids"] = running_bksec_dispatch_risk_ids(
            [risk_id for risk_id in risk_ids if risk_id]
        )
        return super().to_representation(risks)


class ListRiskResponseSerializer(serializers.ModelSerializer):
    """
    List Risk
    """

    status = serializers.CharField(source="display_status", read_only=True)
    experiences = serializers.IntegerField(required=False)
    scene_id = serializers.IntegerField(required=False, allow_null=True)
    event_data = serializers.SerializerMethodField()
    event_content = serializers.SerializerMethodField()
    tags = serializers.SerializerMethodField()
    event_end_time = serializers.SerializerMethodField()
    has_report = serializers.SerializerMethodField()
    report_enabled = serializers.BooleanField(source="strategy.report_enabled", default=False, read_only=True)
    report_auto_render = serializers.BooleanField(source="strategy.report_auto_render", default=True, read_only=True)
    bksec_enabled = serializers.SerializerMethodField()
    bksec_dispatch_allowed = serializers.SerializerMethodField()
    bksec_dispatch_disabled_reason = serializers.SerializerMethodField()

    def get_bksec_dispatch_disabled_reason(self, obj: Risk) -> str:
        """单条入口的可用性原因，尽量与发单接口的同步准入保持一致。"""

        if not self.get_bksec_enabled(obj):
            return ""
        if not (
            obj.status == RiskStatus.AWAIT_PROCESS
            and obj.display_status in (RiskDisplayStatus.AWAIT_PROCESS, RiskDisplayStatus.PROCESSING)
        ):
            return gettext("仅「待处理」「处理中」状态的风险单支持发送至BKSEC")
        if obj.bksec_ticket_finished is False:
            return gettext("该风险存在未办结的 BKSEC 工单")

        from services.web.risk.bksec.service import (
            find_preset_pa,
            running_bksec_dispatch_risk_ids,
        )

        preset_ready = self.context.get("_bksec_preset_ready")
        if preset_ready is None:
            preset_ready = find_preset_pa() is not None
            self.context["_bksec_preset_ready"] = preset_ready
        if not preset_ready:
            return gettext("BKSEC 内置发单套餐未就绪")
        running_risk_ids = self.context.get("_bksec_running_risk_ids")
        if running_risk_ids is None:
            running_risk_ids = running_bksec_dispatch_risk_ids([obj.risk_id])
        if obj.risk_id in running_risk_ids:
            return gettext("该风险已有执行中的 BKSEC 发单任务")
        return ""

    def get_bksec_dispatch_allowed(self, obj: Risk) -> bool:
        return self.get_bksec_enabled(obj) and not self.get_bksec_dispatch_disabled_reason(obj)

    def get_bksec_enabled(self, obj: Risk) -> bool:
        """该风险是否可展示 BKSEC 发单入口：全局 feature 开启且所属策略开启 BKSEC。

        与预览/发单共用 load_bksec_config 的解析口径，避免原始 JSON 非法时列表仍显示入口。
        """

        feature_enabled = self.context.get("_bksec_feature_enabled")
        if feature_enabled is None:
            from apps.feature.constants import FeatureTypeChoices
            from apps.feature.handlers import FeatureHandler

            feature_enabled = FeatureHandler(FeatureTypeChoices.BKSEC).check()
            self.context["_bksec_feature_enabled"] = feature_enabled
        if not feature_enabled:
            return False

        cache = self.context.setdefault("_bksec_strategy_enabled", {})
        strategy_id = getattr(obj, "strategy_id", None)
        if strategy_id not in cache:
            from services.web.risk.bksec.rules import load_bksec_config

            config = load_bksec_config(getattr(obj, "strategy", None))
            cache[strategy_id] = bool(config and config.enabled)
        return cache[strategy_id]

    def get_has_report(self, obj: Risk):
        """
        检查风险是否有报告
        使用 annotated 属性避免 N+1 查询
        """
        return getattr(obj, "_has_report", False)

    def get_event_data(self, obj: Risk):
        """
        返回风险列表中用于展示的事件数据。
        """
        return getattr(obj, "filtered_event_data", {})

    def get_event_content(self, obj):
        return getattr(obj, "event_content_short")

    def get_tags(self, obj: Risk):
        """
        获取风险标签ID列表
        支持从策略获取或快照获取，并优化查询性能
        """
        if hasattr(obj.strategy, 'prefetched_tags'):
            # 使用预加载的数据，避免N+1查询
            return [tag_rel.tag.tag_id for tag_rel in obj.strategy.prefetched_tags]
        else:
            # 回退到实时查询
            return obj.get_tag_ids()

    def get_event_end_time(self, obj: Risk) -> str | None:
        """
        获取事件结束时间。
        如果存在毫秒/微秒，则向上取整到下一秒。
        """
        dt = obj.event_end_time

        if dt is None:
            return None

        # 核心逻辑：检查是否存在微秒
        if dt.microsecond > 0:
            # 1. 先去掉微秒 (归零)
            # 2. 再加上1秒，实现“向上取整”
            dt = dt.replace(microsecond=0) + datetime.timedelta(seconds=1)

        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, timezone.get_current_timezone())

        dt = timezone.localtime(dt)

        # 因为 SerializerMethodField 不会自动使用 settings.py 中的格式，
        # 所以我们需要在这里手动格式化为您的全局格式
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    class Meta:
        model = Risk
        list_serializer_class = ListRiskResponseListSerializer
        fields = [
            "risk_id",
            "event_content",
            "strategy_id",
            "scene_id",
            "event_time",
            "event_end_time",
            "operator",
            "status",
            "current_operator",
            "notice_users",
            "event_data",
            "tags",
            "risk_label",
            "experiences",
            "last_operate_time",
            "title",
            "has_report",
            "report_enabled",
            "report_auto_render",
            "risk_level",
            "bksec_push_status",
            "bksec_ticket_finished",
            "bksec_enabled",
            "bksec_dispatch_allowed",
            "bksec_dispatch_disabled_reason",
        ]


class ProcessApplicationsInfoSerializer(serializers.ModelSerializer):
    rule_count = serializers.IntegerField(default=0, required=False)

    class Meta:
        model = ProcessApplication
        fields = "__all__"


class ApproveConfigSerializer(serializers.Serializer):
    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        if attrs.get("need_approve") and not attrs.get("approve_service_id"):
            raise serializers.ValidationError(gettext("未配置审批流"))
        return data


class CreateProcessApplicationsReqSerializer(ApproveConfigSerializer, serializers.ModelSerializer):
    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"), required=True, help_text="场景ID，用于创建 ResourceBinding，不存入模型"
    )

    class Meta:
        model = ProcessApplication
        fields = [
            "name",
            "sops_template_id",
            "need_approve",
            "approve_service_id",
            "approve_config",
            "description",
            "scene_id",
        ]

    def validate_name(self, name: str) -> str:
        if ProcessApplication.objects.filter(name=name).exists():
            raise serializers.ValidationError(gettext("处理套餐名称重复"))
        return name

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        return data


class UpdateProcessApplicationsReqSerializer(ApproveConfigSerializer, serializers.ModelSerializer):
    id = serializers.CharField()

    class Meta:
        model = ProcessApplication
        fields = [
            "id",
            "name",
            "sops_template_id",
            "need_approve",
            "approve_service_id",
            "approve_config",
            "description",
        ]

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        if ProcessApplication.objects.filter(name=data["name"]).exclude(id=data["id"]).exists():
            raise serializers.ValidationError(gettext("处理套餐名称重复"))
        return data


class RiskRuleInfoSerializer(serializers.ModelSerializer):
    class Meta:
        model = RiskRule
        fields = "__all__"


class RuleScopeValidator(serializers.Serializer):
    @staticmethod
    def _get_rule_scene_id(rule_id: int) -> int | None:
        if not rule_id:
            return None
        return (
            ResourceBindingScene.objects.filter(
                scene__is_deleted=False,
                binding__resource_type=ResourceVisibilityType.RISK_RULE,
                binding__resource_id=str(rule_id),
            )
            .values_list("scene_id", flat=True)
            .first()
        )

    def get_scene_id(self, attrs: dict) -> int | None:
        return attrs.get("scene_id") or self._get_rule_scene_id(attrs.get("rule_id"))

    def _validate_process_application_scene(self, attrs: dict) -> None:
        pa_id = attrs.get("pa_id")
        if pa_id is None:
            return

        scene_id = self.get_scene_id(attrs)
        if scene_id is None:
            return

        if not ProcessApplication.objects.filter(id=pa_id).exists():
            raise serializers.ValidationError(gettext(PROCESS_APPLICATION_NOT_FOUND))

        is_bound = ResourceBindingScene.objects.filter(
            scene_id=scene_id,
            scene__is_deleted=False,
            binding__resource_type=ResourceVisibilityType.PROCESS_APPLICATION,
            binding__resource_id=str(pa_id),
        ).exists()
        if not is_bound:
            raise serializers.ValidationError(gettext("处理套餐[%s]不属于场景[%s]") % (pa_id, scene_id))

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        self._validate_process_application_scene(data)
        return data

    def validate_scope(self, scope: List[dict]) -> List[dict]:
        q = RiskRuleOperator.build_query_filter(scope)
        try:
            Risk.objects.filter(q)
        except ValueError:
            raise serializers.ValidationError(gettext("适用范围匹配值异常"))
        return scope


class CreateRiskRuleReqSerializer(RuleScopeValidator, serializers.ModelSerializer):
    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"), required=True, help_text="场景ID，用于创建 ResourceBinding，不存入模型"
    )

    class Meta:
        model = RiskRule
        fields = ["name", "scope", "pa_id", "pa_params", "auto_close_risk", "scene_id"]

    def validate_name(self, name: str) -> str:
        if RiskRule.objects.filter(name=name).exists():
            raise serializers.ValidationError(gettext("规则名称重复"))
        return name

    def validate_pa_id(self, value):
        _reject_builtin_process_application(value)
        return value

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        return data


class UpdateRiskRuleReqSerializer(RuleScopeValidator, serializers.ModelSerializer):
    class Meta:
        model = RiskRule
        fields = ["rule_id", "name", "scope", "pa_id", "pa_params", "auto_close_risk"]

    def validate_pa_id(self, value):
        _reject_builtin_process_application(value)
        return value

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        if RiskRule.objects.filter(name=data["name"]).exclude(rule_id=data["rule_id"]).exists():
            raise serializers.ValidationError(gettext("规则名称重复"))
        return data


class ToggleRiskRuleRequestSerializer(serializers.ModelSerializer):
    class Meta:
        model = RiskRule
        fields = ["rule_id", "is_enabled"]


class BatchUpdateRiskRulePriorityIndexItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = RiskRule
        fields = ["rule_id", "priority_index", "is_enabled"]


class BatchUpdateRiskRulePriorityIndexReqSerializer(serializers.Serializer):
    scene_id = serializers.IntegerField(label=gettext_lazy("场景ID"))
    config = BatchUpdateRiskRulePriorityIndexItemSerializer(many=True)


class UpdateRiskLabelReqSerializer(serializers.ModelSerializer):
    risk_id = serializers.CharField()
    risk_label = serializers.ChoiceField(choices=RiskLabel.choices)
    new_operators = serializers.ListField(child=serializers.CharField(), required=False)
    description = serializers.CharField(required=False, allow_blank=True)
    revoke_process = serializers.BooleanField(default=True)
    whitelist = serializers.JSONField(required=False)

    class Meta:
        model = Risk
        fields = ["risk_id", "risk_label", "new_operators", "description", "revoke_process", "whitelist"]


class ListRiskRuleReqSerializer(serializers.Serializer):
    scene_id = serializers.IntegerField(label=gettext_lazy("场景ID"), required=True, help_text="按场景过滤处理规则")
    rule_id = serializers.CharField(label=gettext_lazy("Rule ID"), required=False)
    name = serializers.CharField(label=gettext_lazy("Rule Name"), required=False)
    updated_by = serializers.CharField(label=gettext_lazy("Update User"), required=False)
    is_enabled = serializers.CharField(label=gettext_lazy("Is Enabled"), required=False)
    order_field = serializers.CharField(label=gettext_lazy("排序字段"), required=False, allow_null=True, allow_blank=True)
    order_type = serializers.ChoiceField(
        label=gettext_lazy("排序方式"),
        required=False,
        allow_null=True,
        allow_blank=True,
        choices=OrderTypeChoices.choices,
    )

    def to_internal_value(self, data):
        data = super().to_internal_value(data)
        result = {}
        for key, val in data.items():
            # 特殊字段直接透传
            if key in ["order_field", "order_type", "scene_id", "system_id"]:
                if key in ("scene_id", "system_id"):
                    result[key] = val
                continue
            # is_enabled 字段需要拆分为数组，并且转为 bool 值
            if key == "is_enabled":
                result[key] = [strtobool(i) for i in val.split(",") if i]
                continue
            # 自增ID需要转换为数字
            if key == "rule_id":
                result[key] = [int(i) for i in val.split(",") if i]
                continue
            # 名字需要模糊匹配
            if key == "name":
                result[f"{key}__contains"] = [i for i in val.split(",") if i]
                continue
            # 其他字段需要拆分为数组
            result[key] = [i for i in val.split(",") if i]
        # 处理排序
        if data.get("order_field"):
            result["order_field"] = "{}{}".format(
                "-" if data.get("order_type") == OrderTypeChoices.DESC else "", data["order_field"]
            )
        return result


BULK_ACTION_DESCRIPTION_MAX_LENGTH = 1000
BULK_ACTION_MAX_RISK_IDS = 500
BULK_AUTO_PROCESS_MAX_RISK_IDS = 100
BKSEC_DISPATCH_MAX_RISK_IDS = 100
BULK_SELECTION_REQUIRED = "请选择至少一条风险"
PROCESS_APPLICATION_NOT_FOUND = "处理套餐不存在"


def _reject_builtin_process_application(pa_id) -> None:
    """内置套餐（BKSEC 发单）仅供系统自动流程使用，用户入口禁止选择。"""

    if pa_id and ProcessApplication.objects.filter(id=pa_id, is_builtin=True).exists():
        raise serializers.ValidationError(gettext("内置套餐仅用于 BKSEC 发单，请使用「BKSEC发单」"))


class PersonnelRefSerializer(serializers.Serializer):
    """转单人员字段引用。

    - type=user: value 为用户名，可以是 `$OPERATOR` / `$OPERATOR_LEADER` 人员槽
    - type=field: value 为工单字段或 `event_data.xxx` 点路径
    - 直接传字符串视同 `{type: user, value: <str>}`
    - 校验后 user 引用输出用户名字符串；field 引用保留 `{type, value}`，由执行前解析成用户名
    """

    type = serializers.ChoiceField(
        choices=[PersonnelRef.USER, PersonnelRef.FIELD], required=False, default=PersonnelRef.USER
    )
    value = serializers.CharField(allow_blank=False, allow_null=False)

    def to_internal_value(self, data):
        if isinstance(data, str):
            data = {"type": PersonnelRef.USER, "value": data}
        validated = super().to_internal_value(data)
        if validated["type"] == PersonnelRef.USER:
            return validated["value"]
        return {"type": validated["type"], "value": validated["value"]}


class CustomCloseRiskRequestSerializer(serializers.Serializer):
    risk_id = serializers.CharField(label=gettext_lazy("Risk ID"))
    description = serializers.CharField(
        label=gettext_lazy("处理说明"),
        required=False,
        default="",
        allow_blank=True,
        max_length=BULK_ACTION_DESCRIPTION_MAX_LENGTH,
    )


class CustomTransBaseReqSerializer(serializers.Serializer):
    new_operators = serializers.ListField(
        label=gettext_lazy("新处理人"),
        child=PersonnelRefSerializer(),
        min_length=1,
    )
    description = serializers.CharField(
        label=gettext_lazy("处理说明"),
        required=False,
        default="",
        allow_blank=True,
        max_length=BULK_ACTION_DESCRIPTION_MAX_LENGTH,
    )


class CustomTransRiskReqSerializer(CustomTransBaseReqSerializer):
    risk_id = serializers.CharField(label=gettext_lazy("Risk ID"))


class BulkRiskSelectionSerializer(serializers.Serializer):
    """risk_ids 与列表筛选 filters 二选一，filters 与风险列表查询参数一致。"""

    risk_id_limit = None

    risk_ids = FlexibleListField(
        label=gettext_lazy("Risk IDs"),
        child=serializers.CharField(),
        required=False,
        allow_empty=False,
    )
    filters = ListRiskRequestSerializer(label=gettext_lazy("风险列表筛选"), required=False)

    def validate(self, attrs):
        risk_ids = attrs.get("risk_ids")
        filters = attrs.get("filters")
        if risk_ids and filters:
            raise serializers.ValidationError(gettext("risk_ids 与筛选条件不能同时传入"))
        if not risk_ids and not filters:
            raise serializers.ValidationError(gettext(BULK_SELECTION_REQUIRED))
        if risk_ids:
            deduped = sorted(set(risk_ids))
            if self.risk_id_limit is not None and len(deduped) > self.risk_id_limit:
                raise BulkSelectionOverLimit()
            attrs["risk_ids"] = deduped
        return attrs


class BulkCustomTransRiskReqSerializer(BulkRiskSelectionSerializer):
    """批量转单：处理说明必填"""

    risk_id_limit = BULK_ACTION_MAX_RISK_IDS
    new_operators = serializers.ListField(
        label=gettext_lazy("新处理人"),
        child=PersonnelRefSerializer(),
        min_length=1,
    )
    description = serializers.CharField(
        label=gettext_lazy("处理说明"),
        required=True,
        allow_blank=False,
        max_length=BULK_ACTION_DESCRIPTION_MAX_LENGTH,
    )


class RiskExperienceInfoSerializer(serializers.ModelSerializer):
    class Meta:
        model = RiskExperience
        fields = "__all__"


class SaveRiskExperienceReqSerializer(serializers.ModelSerializer):
    class Meta:
        model = RiskExperience
        fields = ["risk_id", "content"]


class ListRiskExperienceReqSerializer(serializers.Serializer):
    risk_id = serializers.CharField()


class ReopenRiskReqSerializer(serializers.Serializer):
    risk_id = serializers.CharField()
    new_operators = serializers.ListField(label=gettext_lazy("新处理人"), child=serializers.CharField(), min_length=1)


class CustomAutoProcessReqSerializer(serializers.Serializer):
    risk_id = serializers.CharField()
    pa_id = serializers.IntegerField()
    pa_params = serializers.JSONField()
    auto_close_risk = serializers.BooleanField()

    def validate_pa_id(self, value):
        _reject_builtin_process_application(value)
        return value


class ToggleProcessApplicationReqSerializer(serializers.Serializer):
    id = serializers.CharField()
    is_enabled = serializers.BooleanField()


class ListProcessApplicationsReqSerializer(serializers.Serializer):
    scene_id = serializers.IntegerField(label=gettext_lazy("场景ID"), required=True, help_text="按场景过滤处理套餐")
    id = serializers.CharField(required=False)
    name = serializers.CharField(required=False)
    updated_by = serializers.CharField(required=False)
    is_enabled = serializers.CharField(required=False)
    order_field = serializers.CharField(label=gettext_lazy("排序字段"), required=False, allow_null=True, allow_blank=True)
    order_type = serializers.ChoiceField(
        label=gettext_lazy("排序方式"),
        required=False,
        allow_null=True,
        allow_blank=True,
        choices=OrderTypeChoices.choices,
    )

    def validate(self, attrs: dict) -> dict:
        data = {}
        attrs = super().validate(attrs)
        # 处理排序
        if attrs.get("order_field"):
            data["order_field"] = "{}{}".format(
                "-" if attrs.pop("order_type", OrderTypeChoices.ASC) == OrderTypeChoices.DESC else "",
                attrs.pop("order_field"),
            )
        # 处理字段
        for key, val in attrs.items():
            # scene_id / system_id 是特殊字段，直接透传
            if key in ("scene_id", "system_id"):
                data[key] = val
                continue
            if key == "is_enabled":
                data[key] = [strtobool(val) for val in val.split(",") if val]
                continue
            if key == "name":
                data[f"{key}__contains"] = [val for val in val.split(",") if val]
                continue
            if key == "id":
                data[key] = [int(val) for val in val.split(",") if val]
                continue
            data[key] = [val for val in val.split(",") if val]
        return data


class ListRuleByPAReqSerializer(serializers.Serializer):
    """套餐关联规则列表。场景套餐可不传 scene_id；全局套餐必须传当前场景。"""

    id = serializers.IntegerField(label=gettext_lazy("处理套餐ID"))
    scene_id = serializers.IntegerField(
        label=gettext_lazy("场景ID"),
        required=False,
        allow_null=True,
        help_text=gettext_lazy("全局套餐必传，只返回该场景下挂在此套餐上的规则；场景套餐沿用自身场景绑定，可不传"),
    )
    order_field = serializers.CharField(label=gettext_lazy("排序字段"), required=False, allow_null=True, allow_blank=True)
    order_type = serializers.ChoiceField(
        label=gettext_lazy("排序方式"),
        required=False,
        allow_null=True,
        allow_blank=True,
        choices=OrderTypeChoices.choices,
    )


class TicketNodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = TicketNode
        # 回调凭证和内部计时字段不属于流转历史接口返回契约
        exclude = [
            "extra",
            "sops_start_time",
            "callback_token",
            "last_synced_at",
            "external_started_at",
            "external_finished_at",
            "local_finished_at",
            "sync_source",
            "terminal_reason",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data.update(instance.extra)
        return data


class ForceRevokeAutoProcessReqSerializer(serializers.Serializer):
    source = serializers.ChoiceField(choices=["revoke", "close"], default="revoke")
    node_id = serializers.CharField()
    risk_id = serializers.CharField()


class ForceRevokeApproveTicketReqSerializer(serializers.Serializer):
    node_id = serializers.CharField()
    risk_id = serializers.CharField()


class RetryAutoProcessReqSerializer(serializers.Serializer):
    node_id = serializers.CharField()
    risk_id = serializers.CharField()


class GetRiskFieldsByStrategyRequestSerializer(serializers.Serializer):
    strategy_id = serializers.IntegerField()


class GetRiskFieldsByStrategyResponseSerializer(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    unique = serializers.BooleanField(default=False)


class RetrieveRiskStrategyInfoAPIGWRequestSerializer(serializers.Serializer):
    risk_id = serializers.CharField()
    lite_mode = serializers.BooleanField(required=False, default=True)


class DrillConfigVisibilitySerializer(DrillConfig.drf_serializer):
    """Web 口径下钻配置：在基础配置之上附加场景可见性与工具基础信息

    这些字段需显式声明，否则 ResponseSerializer 二次序列化时会因缺少字段声明而被丢弃。
    """

    is_visible = serializers.BooleanField(required=False, allow_null=True, default=False, label=gettext_lazy("场景是否可见"))
    tool_name = serializers.CharField(required=False, allow_null=True, label=gettext_lazy("工具名称"))
    tool_type = serializers.CharField(required=False, allow_null=True, label=gettext_lazy("工具类型"))


class EventFieldWithVisibilitySerializer(EventFieldSerializer):
    """Web 口径事件字段：drill_config 条目携带可见性标注"""

    drill_config = DrillConfigVisibilitySerializer(label=gettext_lazy("下钻配置"), many=True, default=list, allow_null=True)


class RetrieveRiskStrategyInfoResponseSerializer(serializers.ModelSerializer):
    # web 口径：保留策略配置的全部下钻工具并标注 is_visible/tool_name/tool_type；
    # APIGW/MCP 口径置 False：剔除场景不可见工具的 drill 条目，不输出附加键
    keep_invisible_drill_tools = True

    scene_id = serializers.SerializerMethodField()
    strategy_name = serializers.CharField(label=gettext_lazy("Strategy Name"))
    strategy_type = serializers.CharField(label=gettext_lazy("Strategy Type"))
    event_basic_field_configs = serializers.ListField(
        label=gettext_lazy("Event Basic Field Configs"),
        child=EventFieldWithVisibilitySerializer(),
        required=False,
        allow_empty=True,
    )
    event_data_field_configs = serializers.ListField(
        label=gettext_lazy("Event Data Field Configs"),
        child=EventFieldWithVisibilitySerializer(),
        required=False,
        allow_empty=True,
    )
    event_evidence_field_configs = serializers.ListField(
        label=gettext_lazy("Event Evidence Field Configs"),
        child=EventFieldWithVisibilitySerializer(),
        required=False,
        allow_empty=True,
    )
    risk_meta_field_config = serializers.ListField(
        label=gettext_lazy("Risk Meta Field Config"),
        child=EventFieldWithVisibilitySerializer(),
        required=False,
        allow_empty=True,
    )

    class Meta:
        model = Strategy
        fields = [
            "scene_id",
            "strategy_name",
            "strategy_type",
            "risk_level",
            "risk_hazard",
            "risk_guidance",
            "event_basic_field_configs",
            "event_data_field_configs",
            "event_evidence_field_configs",
            "risk_meta_field_config",
        ]

    def get_scene_id(self, obj: Strategy) -> int | None:
        return get_strategy_scene_id(obj.strategy_id)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["event_data_field_configs"] = merge_select_field_type(instance, data.get("event_data_field_configs", []))
        # 对基础字段描述进行国际化
        event_basic_field_configs = data.get("event_basic_field_configs") or []
        for config in event_basic_field_configs:
            config["display_name"] = gettext(config["display_name"])
            # 兼容历史数据
            if config["field_name"] == EventMappingFields.RAW_EVENT_ID.field_name:
                config["description"] = str(RAW_EVENT_ID_REMARK)
        # 按风险归属场景标注/过滤下钻工具（展示态与执行鉴权同口径）：
        # web 口径保留全部策略配置工具并标注 is_visible，APIGW/MCP 口径剔除不可见工具条目
        if "risk_scene_id" in self.context:
            from services.web.scene.filters import (
                annotate_drill_tools_visibility_by_scene,
                filter_drill_tools_by_scene,
            )

            risk_scene_id = self.context.get("risk_scene_id")
            process_drill_configs = (
                annotate_drill_tools_visibility_by_scene
                if self.keep_invisible_drill_tools
                else filter_drill_tools_by_scene
            )
            for field_key in (
                "event_basic_field_configs",
                "event_data_field_configs",
                "event_evidence_field_configs",
                "risk_meta_field_config",
            ):
                data[field_key] = process_drill_configs(data.get(field_key) or [], risk_scene_id)
        return data


class EventFieldAPIGWSerializer(EventFieldSerializer):
    enum_mappings = serializers.JSONField(required=False, allow_null=True)


class RetrieveRiskStrategyInfoAPIGWResponseSerializer(RetrieveRiskStrategyInfoResponseSerializer):
    # APIGW/MCP 口径：剔除场景不可见工具的 drill 条目，不输出附加键
    keep_invisible_drill_tools = False

    event_basic_field_configs = serializers.ListField(
        label=gettext_lazy("Event Basic Field Configs"),
        child=EventFieldAPIGWSerializer(),
        required=False,
        allow_empty=True,
    )
    event_data_field_configs = serializers.ListField(
        label=gettext_lazy("Event Data Field Configs"),
        child=EventFieldAPIGWSerializer(),
        required=False,
        allow_empty=True,
    )
    event_evidence_field_configs = serializers.ListField(
        label=gettext_lazy("Event Evidence Field Configs"),
        child=EventFieldAPIGWSerializer(),
        required=False,
        allow_empty=True,
    )
    risk_meta_field_config = serializers.ListField(
        label=gettext_lazy("Risk Meta Field Config"),
        child=EventFieldAPIGWSerializer(),
        required=False,
        allow_empty=True,
    )

    def __init__(self, *args, **kwargs):
        self.lite_mode = kwargs.pop("lite_mode", True)
        super().__init__(*args, **kwargs)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not self.lite_mode:
            return data
        for field_key in (
            "event_basic_field_configs",
            "event_data_field_configs",
            "event_evidence_field_configs",
            "risk_meta_field_config",
        ):
            field_configs = data.get(field_key, [])
            # lite_mode 模式下：移除 enum_mappings，并过滤掉没有 drill_config 的字段
            filtered_configs = []
            for field_config in field_configs:
                if isinstance(field_config, dict):
                    field_config.pop("enum_mappings", None)
                    # 只保留有 drill_config 配置的字段
                    drill_config = field_config.get("drill_config")
                    if drill_config:
                        filtered_configs.append(field_config)
            data[field_key] = filtered_configs
        return data


class RiskExportReqSerializer(serializers.Serializer):
    """风险导出请求。

    支持两种导出范围：传 risk_ids 表示用户勾选导出；传 risk_view_type 和 filters 表示按当前视图筛选结果导出。
    risk_ids 与 filters 不能同时传入。
    """

    risk_ids = serializers.ListField(
        label=gettext_lazy("风险 ID 列表"),
        help_text=gettext_lazy("用户勾选导出时传入的风险 ID 列表；与 filters 二选一，最多支持导出配置上限条。"),
        child=serializers.CharField(),
        required=False,
        allow_empty=False,
        max_length=settings.RISK_EXPORT_ASYNC_MAX_COUNT,
    )
    risk_view_type = serializers.ChoiceField(
        label=gettext_lazy("风险视图类型"),
        help_text=gettext_lazy("导出来源视图，例如待我处理、我的关注、处理历史、场景风险、所有风险；用于确定筛选范围和导出文件名。"),
        required=True,
        choices=RiskViewType.choices,
    )
    filters = ListRiskRequestSerializer(
        label=gettext_lazy("风险筛选条件"),
        help_text=gettext_lazy("范围导出时传入，结构与风险列表查询参数一致；与 risk_ids 二选一。"),
        required=False,
    )

    def validate(self, attrs: dict) -> dict:
        risk_ids = attrs.get("risk_ids")
        filters = attrs.get("filters")

        if risk_ids and filters:
            raise serializers.ValidationError(gettext("risk_ids 与筛选条件不能同时传入"))

        attrs["filters"] = filters or {}
        return attrs


class RiskExportAsyncRespSerializer(serializers.Serializer):
    """风险异步导出响应"""

    export_type = serializers.CharField(label=gettext_lazy("Export Type"))
    task_id = serializers.CharField(label=gettext_lazy("Task ID"))
    notice_users = serializers.ListField(label=gettext_lazy("Notice Users"), child=serializers.CharField())
    total = serializers.IntegerField(label=gettext_lazy("Total"))
    message = serializers.CharField(label=gettext_lazy("Message"))


class AIPreviewRequestSerializer(serializers.Serializer):
    """AI 智能体预览请求序列化器"""

    risk_id = serializers.CharField(label=gettext_lazy("风险ID"))
    ai_variables = serializers.ListField(
        child=AIVariableConfig.drf_serializer(),
        label=gettext_lazy("AI变量配置列表"),
        min_length=1,
        help_text=gettext_lazy("至少需要配置一个 AI 变量"),
    )


class AsyncTaskResponseSerializer(serializers.Serializer):
    """异步任务提交响应序列化器"""

    task_id = serializers.CharField(label=gettext_lazy("异步任务ID"))
    status = serializers.CharField(
        label=gettext_lazy("任务状态"), help_text=gettext_lazy("PENDING / RUNNING / SUCCESS / FAILURE")
    )


class TaskResultRequestSerializer(serializers.Serializer):
    """查询任务结果请求序列化器"""

    task_id = serializers.CharField(label=gettext_lazy("异步任务ID"))


class TaskResultResponseSerializer(serializers.Serializer):
    """查询任务结果响应序列化器"""

    task_id = serializers.CharField(label=gettext_lazy("异步任务ID"))
    status = serializers.CharField(
        label=gettext_lazy("任务状态"), help_text=gettext_lazy("PENDING / RUNNING / SUCCESS / FAILURE")
    )
    result = serializers.JSONField(
        label=gettext_lazy("任务结果"),
        help_text=gettext_lazy("SUCCESS 时返回结果，FAILURE 时返回错误信息"),
        allow_null=True,
        required=False,
    )


# ============ 风险报告相关序列化器 ============


class ListRiskBriefRequestSerializer(serializers.Serializer):
    """
    获取风险简要列表请求序列化器
    """

    strategy_id = serializers.IntegerField(required=False, label=gettext_lazy("策略ID"))
    start_time = serializers.DateTimeField(required=True, label=gettext_lazy("开始时间"))
    end_time = serializers.DateTimeField(required=True, label=gettext_lazy("结束时间"))


class ListAllRiskRuleReqSerializer(serializers.Serializer):
    """风险规则 all 接口请求参数（按场景过滤）"""

    scene_id = serializers.IntegerField(label=gettext_lazy("场景ID"), required=True)


class ListAllProcessApplicationsReqSerializer(serializers.Serializer):
    """处理套餐 all 接口请求参数（按场景过滤）"""

    scene_id = serializers.IntegerField(label=gettext_lazy("场景ID"), required=True)
    # 不传表示不过滤；True 只返回有执行记录的套餐，False 只返回没有执行记录的套餐
    has_execution_records = serializers.BooleanField(
        label=gettext_lazy("是否有执行记录"), required=False, allow_null=True, default=None
    )
    # 是否包含内置套餐（BKSEC 发单）。选择套餐的场景传 False。
    include_builtin = serializers.BooleanField(label=gettext_lazy("是否包含内置套餐"), required=False, default=True)


class ListRiskBriefResponseSerializer(serializers.ModelSerializer):
    """
    获取风险简要列表响应序列化器
    """

    class Meta:
        model = Risk
        fields = ["risk_id", "title", "strategy_id", "created_at"]


class UpdateRiskRequestSerializer(serializers.Serializer):
    """
    编辑风险请求序列化器
    """

    risk_id = serializers.CharField(label=gettext_lazy("风险ID"))
    title = serializers.CharField(required=False, label=gettext_lazy("风险标题"), max_length=256)


class RiskReportModelSerializer(serializers.ModelSerializer):
    """
    风险报告 ModelSerializer（用于创建/编辑响应）
    """

    auto_generate = serializers.BooleanField(
        label=gettext_lazy("是否开启自动生成报告"),
        source="risk.auto_generate_report",
        read_only=True,
    )

    class Meta:
        model = RiskReport
        fields = ["content", "status", "auto_generate", "created_at", "updated_at"]


class CreateRiskReportRequestSerializer(serializers.Serializer):
    """
    创建风险报告请求序列化器
    """

    risk_id = serializers.CharField(label=gettext_lazy("风险ID"))
    content = serializers.CharField(label=gettext_lazy("报告内容"))
    auto_generate = serializers.BooleanField(
        required=False,
        default=False,
        label=gettext_lazy("是否开启自动生成报告"),
    )


class UpdateRiskReportRequestSerializer(serializers.Serializer):
    """
    编辑风险报告请求序列化器
    """

    risk_id = serializers.CharField(label=gettext_lazy("风险ID"))
    content = serializers.CharField(label=gettext_lazy("报告内容"))
    auto_generate = serializers.BooleanField(
        default=False,
        label=gettext_lazy("是否开启自动生成报告"),
    )


class GenerateRiskReportRequestSerializer(serializers.Serializer):
    """
    生成风险报告请求序列化器
    """

    risk_id = serializers.CharField(label=gettext_lazy("风险ID"))


class GenerateRiskReportResponseSerializer(serializers.Serializer):
    """
    生成风险报告响应序列化器
    """

    task_id = serializers.CharField(label=gettext_lazy("异步任务ID"))
    status = serializers.CharField(label=gettext_lazy("任务状态"))


class EventFieldsForAIRequestSerializer(serializers.Serializer):
    strategy_ids = serializers.CharField(
        label=gettext_lazy("Strategy IDs"),
        required=False,
        allow_blank=True,
        help_text=gettext_lazy("逗号分隔的策略 ID 列表"),
    )
    keyword = serializers.CharField(
        label=gettext_lazy("Keyword"),
        required=False,
        allow_blank=True,
        default="",
        help_text=gettext_lazy("按字段名或显示名模糊搜索，多个关键字用逗号分隔（OR 匹配）"),
    )

    def validate_strategy_ids(self, value):
        if not value:
            return []
        result = []
        for item in value.split(","):
            item = item.strip()
            if not item:
                continue
            try:
                result.append(int(item))
            except ValueError:
                raise serializers.ValidationError(gettext_lazy("策略 ID 必须为整数，无效值：%s") % item)
        return result


class EventFieldsBriefItemSerializer(serializers.Serializer):
    field_name = serializers.CharField(label=gettext_lazy("字段名"))
    display_name = serializers.CharField(label=gettext_lazy("字段显示名"), required=False)


class EventFieldsBriefResponseSerializer(serializers.Serializer):
    results = EventFieldsBriefItemSerializer(
        many=True,
        label=gettext_lazy("字段列表"),
        help_text=gettext_lazy("最多返回 AI_EVENT_FIELDS_BRIEF_MAX 条（默认100，可通过环境变量 BKAPP_AI_EVENT_FIELDS_BRIEF_MAX 调整）"),
    )


class NL2RiskTagItemSerializer(serializers.Serializer):
    id = serializers.IntegerField(label=gettext_lazy("Tag ID"))
    name = serializers.CharField(label=gettext_lazy("Tag Name"))


class NL2RiskStrategyItemSerializer(serializers.Serializer):
    id = serializers.IntegerField(label=gettext_lazy("Strategy ID"))
    name = serializers.CharField(label=gettext_lazy("Strategy Name"))


class NL2RiskSceneItemSerializer(serializers.Serializer):
    id = serializers.IntegerField(label=gettext_lazy("Scene ID"))
    name = serializers.CharField(label=gettext_lazy("Scene Name"))


class NL2RiskFilterRequestSerializer(OptionalScopeQuerySerializer):
    query = serializers.CharField(label=gettext_lazy("Natural Language Query"), allow_blank=False, max_length=2048)
    tags = NL2RiskTagItemSerializer(label=gettext_lazy("Tags"), many=True, required=False, default=list)
    strategies = NL2RiskStrategyItemSerializer(
        label=gettext_lazy("Strategies"), many=True, required=False, default=list
    )
    scenes = NL2RiskSceneItemSerializer(
        label=gettext_lazy("Scenes"),
        many=True,
        required=False,
        default=list,
        help_text=gettext_lazy("当前可用场景列表，透传给 NL2RiskFilter 模型。"),
    )
    thread_id = serializers.CharField(
        label=gettext_lazy("Thread ID"),
        required=False,
        allow_blank=True,
        default="",
        help_text=gettext_lazy("会话标识，用于多轮对话。不传则每次生成新的。"),
    )
    risk_view_type = serializers.ChoiceField(
        label=gettext_lazy("Risk View Type"),
        choices=RiskViewType.choices,
        required=False,
        allow_blank=True,
        default=RiskViewType.ALL,
        help_text=gettext_lazy("当前搜索所属的风险视图类型（如 all/scene/confirm），用于记录搜索历史。"),
    )


class NL2RiskFilterResponseSerializer(serializers.Serializer):
    filter_conditions = serializers.DictField(label=gettext_lazy("Filter Conditions"), default=dict)
    thread_id = serializers.CharField(label=gettext_lazy("Thread ID"))
    message = serializers.CharField(label=gettext_lazy("AI Message"), default="", allow_blank=True)


class ListNL2RiskFilterLogRequestSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        label=gettext_lazy("Status"),
        choices=NL2RiskFilterLogStatus.choices,
        required=False,
        allow_blank=True,
        default="",
    )
    risk_view_type = serializers.ChoiceField(
        label=gettext_lazy("Risk View Type"),
        choices=RiskViewType.choices,
        required=False,
        allow_blank=True,
        default="",
        help_text=gettext_lazy("按风险视图类型过滤搜索历史，如 all/scene/confirm。"),
    )
    start_time = serializers.DateTimeField(label=gettext_lazy("Start Time"), required=False, default=None)
    end_time = serializers.DateTimeField(label=gettext_lazy("End Time"), required=False, default=None)
    deduplicate = serializers.BooleanField(
        label=gettext_lazy("Deduplicate"),
        help_text=gettext_lazy("是否按 query 去重，仅返回相同 query 的最新一条记录"),
        default=True,
    )


class NL2RiskFilterLogResponseSerializer(serializers.ModelSerializer):
    class Meta:
        model = NL2RiskFilterLog
        fields = [
            "id",
            "query",
            "response_data",
            "status",
            "risk_view_type",
        ]


# ============ Agent Report 相关序列化器 ============


class ListAnalyseReportScenarioResponseSerializer(serializers.ModelSerializer):
    """场景列表响应"""

    class Meta:
        model = AnalyseReportScenario
        fields = [
            "scenario_id",
            "scenario_key",
            "name",
            "description",
            "report_type",
            "is_builtin",
            "priority",
        ]


class GenerateAnalyseReportRequestSerializer(serializers.Serializer):
    """生成AI分析报告请求

    通过 target_risks_filter 接收和 list_risk 接口一样的所有过滤参数，
    前端页面上提交的过滤条件会直接放入该字段中传入。
    这些过滤参数会作为 prompt_params 存入报告，仅用于后端按发起人权限筛选并绑定报告风险。
    """

    scenario_key = serializers.CharField(
        label=gettext_lazy("场景标识"),
        required=False,
        allow_blank=True,
        default="",
    )
    report_type = serializers.ChoiceField(
        label=gettext_lazy("报告类型"),
        choices=AnalyseReportType.choices,
    )
    generate_title = serializers.BooleanField(label=gettext_lazy("是否生成标题"), required=False, default=False)
    title = serializers.CharField(
        label=gettext_lazy("报告标题"), max_length=255, required=False, allow_blank=True, default=""
    )
    analysis_scope = serializers.CharField(
        label=gettext_lazy("分析范围描述"),
        required=False,
        allow_blank=True,
        default="",
    )
    custom_prompt = serializers.CharField(
        label=gettext_lazy("自定义分析描述"),
        required=False,
        allow_blank=True,
        default="",
    )
    target_risks_filter = serializers.JSONField(
        label=gettext_lazy("风险过滤条件"),
        required=False,
        default=dict,
        help_text=gettext_lazy(
            "与 list_risk 接口一致的过滤参数，如 "
            '{"start_time": "2025-09-16 20:04:51", "end_time": "2026-03-16 20:04:51", '
            '"operator": "zhangsan", "use_bkbase": true, "datetime_origin": "now-6M,now"}'
        ),
    )

    def validate_target_risks_filter(self, value):
        serializer = ListRiskRequestSerializer(data=value or {})
        if not serializer.is_valid():
            raise serializers.ValidationError(serializer.errors)
        return value or {}

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if not attrs.get("generate_title") and not attrs.get("title"):
            raise serializers.ValidationError({"title": gettext_lazy("报告标题不能为空")})
        return attrs


class GenerateAnalyseReportResponseSerializer(serializers.Serializer):
    """生成AI分析报告响应"""

    report_id = serializers.IntegerField(label=gettext_lazy("报告ID"))
    task_id = serializers.CharField(label=gettext_lazy("异步任务ID"))
    status = serializers.CharField(label=gettext_lazy("任务状态"))
    title_task_id = serializers.CharField(label=gettext_lazy("标题生成任务ID"), required=False, allow_blank=True)
    title_task_status = serializers.CharField(label=gettext_lazy("标题生成任务状态"), required=False, allow_blank=True)


class RetryAnalyseReportRequestSerializer(serializers.Serializer):
    """重试 AI 分析报告请求"""

    report_id = serializers.IntegerField(label=gettext_lazy("报告ID"))


class RetryAnalyseReportResponseSerializer(serializers.Serializer):
    """重试 AI 分析报告响应"""

    report_id = serializers.IntegerField(label=gettext_lazy("报告ID"))
    task_id = serializers.CharField(label=gettext_lazy("异步任务ID"))
    status = serializers.CharField(label=gettext_lazy("任务状态"))


class ListAnalyseReportRequestSerializer(serializers.Serializer):
    """历史报告列表请求"""

    SORT_CHOICES = ["created_at", "-created_at", "risk_count", "-risk_count"]

    keyword = serializers.CharField(
        label=gettext_lazy("搜索关键词"),
        required=False,
        allow_blank=True,
        default="",
        help_text=gettext_lazy("模糊搜索报告标题、分析范围、生成人"),
    )
    title = serializers.CharField(
        label=gettext_lazy("报告标题"),
        required=False,
        allow_blank=True,
        default="",
        help_text=gettext_lazy("按报告标题模糊筛选"),
    )
    analysis_scope = serializers.CharField(
        label=gettext_lazy("分析范围"),
        required=False,
        allow_blank=True,
        default="",
        help_text=gettext_lazy("按分析范围模糊筛选"),
    )
    report_type = serializers.ChoiceField(
        label=gettext_lazy("报告类型筛选"),
        choices=AnalyseReportType.choices,
        required=False,
        allow_blank=True,
    )
    status = serializers.ChoiceField(
        label=gettext_lazy("报告状态筛选"),
        choices=AnalyseReportStatus.choices,
        required=False,
        allow_blank=True,
        default="",
    )
    sort = serializers.ListField(
        child=serializers.ChoiceField(choices=SORT_CHOICES),
        required=False,
        default=["-created_at"],
        help_text=gettext_lazy('排序字段，如 ["-risk_count", "-created_at"]'),
    )


def _get_analyse_report_error_message(extra_info) -> str | None:
    if not isinstance(extra_info, dict):
        return None
    error = extra_info.get("error")
    if isinstance(error, dict) and error.get("error_message"):
        return error["error_message"]
    return extra_info.get("error_message") or None


class ListAnalyseReportResponseSerializer(serializers.ModelSerializer):
    """历史报告列表响应"""

    error_message = serializers.SerializerMethodField(help_text=gettext_lazy("报告生成失败时的错误信息"))

    def get_error_message(self, obj) -> str | None:
        return _get_analyse_report_error_message(obj.extra_info)

    class Meta:
        model = AnalyseReport
        fields = [
            "report_id",
            "title",
            "report_type",
            "analysis_scope",
            "risk_count",
            "status",
            "extra_info",
            "error_message",
            "title_generating",
            "created_by",
            "created_at",
        ]


class RetrieveAnalyseReportRequestSerializer(serializers.Serializer):
    """报告详情请求"""

    report_id = serializers.IntegerField(label=gettext_lazy("报告ID"))


class RetrieveAnalyseReportResponseSerializer(serializers.ModelSerializer):
    """报告详情响应"""

    risk_ids = serializers.SerializerMethodField()
    scenario_name = serializers.CharField(source="scenario.name", default="", read_only=True)
    error_message = serializers.SerializerMethodField(help_text=gettext_lazy("报告生成失败时的错误信息"))
    content_format = serializers.SerializerMethodField(help_text=gettext_lazy("报告正文格式：MARKDOWN或HTML；历史记录自动识别"))

    def get_content_format(self, obj) -> str:
        """优先读取格式标识；历史正文无标识时使用公共识别规则。"""
        return resolve_content_format(obj.content, obj.extra_info.get("content_format"))

    def get_risk_ids(self, obj) -> List[str]:
        return list(obj.report_risks.values_list("risk_id", flat=True))

    def get_error_message(self, obj) -> str | None:
        return _get_analyse_report_error_message(obj.extra_info)

    class Meta:
        model = AnalyseReport
        fields = [
            "report_id",
            "title",
            "report_type",
            "content",
            "content_format",
            "analysis_scope",
            "risk_count",
            "risk_ids",
            "scenario_name",
            "status",
            "extra_info",
            "error_message",
            "title_task_id",
            "title_generating",
            "prompt_params",
            "custom_prompt",
            "created_by",
            "created_at",
            "updated_at",
        ]


class UpdateAnalyseReportRequestSerializer(serializers.Serializer):
    """编辑报告请求"""

    report_id = serializers.IntegerField(label=gettext_lazy("报告ID"))
    title = serializers.CharField(label=gettext_lazy("报告标题"), max_length=255, required=False)
    content = serializers.CharField(label=gettext_lazy("报告正文(Markdown或HTML)"), required=False, trim_whitespace=False)
    content_format = serializers.ChoiceField(
        choices=ReportContentFormat.choices, required=False, help_text=gettext_lazy("正文格式；省略时自动识别新正文，不沿用旧格式")
    )

    def validate_content(self, value):
        """保留正文原有空格，同时继续拒绝纯空白报告。"""
        if not value.strip():
            raise serializers.ValidationError(gettext_lazy("报告正文不能为空"))
        return value

    def validate(self, attrs):
        """格式标识只能与本次正文一同更新。"""
        if "content_format" in attrs and "content" not in attrs:
            raise serializers.ValidationError({"content_format": gettext_lazy("更新格式时须同时提交正文")})
        return attrs


class DeleteAnalyseReportRequestSerializer(serializers.Serializer):
    """删除报告请求"""

    report_id = serializers.IntegerField(label=gettext_lazy("报告ID"))


class ExportAnalyseReportRequestSerializer(serializers.Serializer):
    """导出报告请求"""

    report_id = serializers.IntegerField(label=gettext_lazy("报告ID"))
    export_format = serializers.ChoiceField(
        label=gettext_lazy("导出格式"),
        choices=[("pdf", "PDF"), ("markdown", "Markdown")],
    )


class ListAnalyseReportRiskRequestSerializer(serializers.Serializer):
    """报告关联风险列表请求。

    多值字段支持数组、重复查询参数或逗号分隔字符串，语义与 APIGW 资源定义保持一致。
    """

    report_id = serializers.IntegerField(label=gettext_lazy("报告ID"))
    page = serializers.IntegerField(label=gettext_lazy("页码"), required=False, min_value=1)
    page_size = serializers.IntegerField(label=gettext_lazy("单页数量"), required=False, min_value=1, max_value=100)
    risk_id = FlexibleListField(
        label=gettext_lazy("风险ID"),
        help_text=gettext_lazy("风险ID，支持多个值；仅在报告已绑定风险内筛选"),
        child=serializers.CharField(),
        required=False,
        default=list,
    )
    risk_level = FlexibleListField(
        label=gettext_lazy("风险等级"),
        help_text=gettext_lazy("风险等级，支持多个值"),
        child=serializers.ChoiceField(choices=RiskLevel.choices),
        required=False,
        default=list,
    )
    status = FlexibleListField(
        label=gettext_lazy("风险状态"),
        help_text=gettext_lazy("风险状态，支持多个值"),
        child=serializers.ChoiceField(choices=RiskStatus.choices),
        required=False,
        default=list,
    )
    risk_label = FlexibleListField(
        label=gettext_lazy("风险标签"),
        help_text=gettext_lazy("风险标签，支持多个值"),
        child=serializers.ChoiceField(choices=RiskLabel.choices),
        required=False,
        default=list,
    )
    keyword = serializers.CharField(
        label=gettext_lazy("搜索关键词"),
        help_text=gettext_lazy("搜索关键词，匹配 risk_id、title、event_content"),
        required=False,
        allow_blank=True,
        default="",
    )
    with_detail = serializers.BooleanField(
        label=gettext_lazy("是否返回风险详情"),
        help_text=gettext_lazy("是否返回风险自身完整详情；不返回风险报告 report 字段"),
        required=False,
        default=False,
    )

    def validate_keyword(self, value: str) -> str:
        return value.strip()


class ListAnalyseReportRiskResponseSerializer(serializers.Serializer):
    """报告关联风险列表响应。

    默认返回报告已绑定风险的基础信息；with_detail=true 时追加风险自身完整详情，不包含风险报告 report 字段。
    """

    risk_id = serializers.CharField(label=gettext_lazy("风险ID"), help_text=gettext_lazy("风险ID"))
    title = serializers.CharField(
        label=gettext_lazy("风险标题"), help_text=gettext_lazy("风险标题"), allow_blank=True, allow_null=True
    )
    detail = serializers.DictField(
        label=gettext_lazy("风险详情"),
        help_text=gettext_lazy("风险自身完整详情，仅 with_detail=true 时返回，不包含风险报告 report 字段"),
        required=False,
    )
    risk_level = serializers.CharField(
        label=gettext_lazy("风险等级"),
        help_text=gettext_lazy("命中策略风险等级"),
        required=False,
        allow_blank=True,
        allow_null=True,
        default="",
    )
    strategy_id = serializers.IntegerField(
        label=gettext_lazy("命中策略ID"), help_text=gettext_lazy("命中策略ID"), required=False
    )
    status = serializers.CharField(label=gettext_lazy("风险状态"), help_text=gettext_lazy("风险状态"), allow_blank=True)
    event_time = serializers.DateTimeField(
        label=gettext_lazy("首次发现时间"), help_text=gettext_lazy("首次发现时间"), required=False, allow_null=True
    )
    event_end_time = serializers.DateTimeField(
        label=gettext_lazy("最后发现时间"), help_text=gettext_lazy("最后发现时间"), required=False, allow_null=True
    )
    operator = serializers.JSONField(
        label=gettext_lazy("责任人"), help_text=gettext_lazy("责任人"), required=False, allow_null=True
    )
    current_operator = serializers.JSONField(
        label=gettext_lazy("当前处理人"), help_text=gettext_lazy("当前处理人"), required=False, allow_null=True
    )
    risk_label = serializers.CharField(
        label=gettext_lazy("风险标签"),
        help_text=gettext_lazy("风险标签"),
        required=False,
        allow_blank=True,
        allow_null=True,
    )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not isinstance(instance, dict):
            # 风险等级已快照化，直接读 Risk 自身字段，不再关联策略
            data["risk_level"] = getattr(instance, "risk_level", None)
        if self.context.get("with_detail"):
            data["detail"] = RiskInfoWithoutReportSerializer(instance).data
        else:
            data.pop("detail", None)
        return data


class ListAnalyseReportRiskPageResponseSerializer(serializers.Serializer):
    """报告关联风险分页响应"""

    page = serializers.IntegerField(label=gettext_lazy("当前页码"))
    num_pages = serializers.IntegerField(label=gettext_lazy("总页数"))
    total = serializers.IntegerField(label=gettext_lazy("总数量"))
    results = ListAnalyseReportRiskResponseSerializer(label=gettext_lazy("风险列表"), many=True)


class ListAnalyseReportByRiskRequestSerializer(serializers.Serializer):
    """风险反查报告请求"""

    risk_id = serializers.CharField(label=gettext_lazy("风险ID"))


class ConfirmRiskRequestSerializer(serializers.Serializer):
    """确认风险请求"""

    risk_id = serializers.CharField(label=gettext_lazy("风险 ID"), required=True)
    description = serializers.CharField(
        label=gettext_lazy("确认说明"),
        required=False,
        default="",
        allow_blank=True,
    )


class BatchConfirmRiskRequestSerializer(BulkRiskSelectionSerializer):
    """批量确认风险请求"""

    risk_id_limit = BULK_ACTION_MAX_RISK_IDS
    description = serializers.CharField(
        label=gettext_lazy("确认说明"),
        required=True,
        allow_blank=False,
        max_length=BULK_ACTION_DESCRIPTION_MAX_LENGTH,
    )


class ConfirmAsMisReportRequestSerializer(serializers.Serializer):
    """确认为误报请求"""

    risk_id = serializers.CharField(label=gettext_lazy("风险 ID"), required=True)
    description = serializers.CharField(
        label=gettext_lazy("描述"),
        required=False,
        default="",
        allow_blank=True,
    )
    whitelist = serializers.JSONField(required=False)


class BatchConfirmAsMisReportRequestSerializer(BulkRiskSelectionSerializer):
    """批量确认为误报请求"""

    risk_id_limit = BULK_ACTION_MAX_RISK_IDS
    description = serializers.CharField(
        label=gettext_lazy("误报说明"),
        required=True,
        allow_blank=False,
        max_length=BULK_ACTION_DESCRIPTION_MAX_LENGTH,
    )
    whitelist = serializers.JSONField(required=False)


# ---------------------------------------------------------------------------
# 批量处理 (Batch Actions) · 批量处理弹窗新增
# ---------------------------------------------------------------------------


class BulkCloseReqSerializer(BulkRiskSelectionSerializer):
    """批量人工关单"""

    risk_id_limit = BULK_ACTION_MAX_RISK_IDS
    description = serializers.CharField(
        label=gettext_lazy("处理说明"),
        required=True,
        allow_blank=False,
        max_length=BULK_ACTION_DESCRIPTION_MAX_LENGTH,
    )


class BulkMisreportReqSerializer(BulkRiskSelectionSerializer):
    """批量标记误报"""

    risk_id_limit = BULK_ACTION_MAX_RISK_IDS
    description = serializers.CharField(
        label=gettext_lazy("误报说明"),
        required=False,
        allow_blank=True,
        default="",
        max_length=BULK_ACTION_DESCRIPTION_MAX_LENGTH,
    )
    revoke_process = serializers.BooleanField(required=False, default=True)
    whitelist = serializers.JSONField(required=False)


class BulkUnmisreportReqSerializer(BulkRiskSelectionSerializer):
    """批量解除误报：仅已关单且标签为误报的风险可执行"""

    risk_id_limit = BULK_ACTION_MAX_RISK_IDS
    new_operators = serializers.ListField(
        label=gettext_lazy("新处理人"),
        child=PersonnelRefSerializer(),
        required=False,
        default=list,
    )


class BulkAutoProcessReqSerializer(BulkRiskSelectionSerializer):
    """批量执行处理套餐"""

    risk_id_limit = BULK_AUTO_PROCESS_MAX_RISK_IDS
    pa_id = serializers.IntegerField(label=gettext_lazy("处理套餐 ID"))
    pa_params = serializers.JSONField(label=gettext_lazy("处理套餐参数"))
    auto_close_risk = serializers.BooleanField(required=False, default=False)

    def validate_pa_id(self, value):
        _reject_builtin_process_application(value)
        return value


class BkSecDispatchReqSerializer(BulkRiskSelectionSerializer):
    """手动发送 BKSEC 工单（单条/批量共用）"""

    risk_id_limit = BKSEC_DISPATCH_MAX_RISK_IDS


class BatchActionsPreviewReqSerializer(BulkRiskSelectionSerializer):
    """批量处理按钮预览。确认、关单、转单、误报超过 500 条返回 400。"""

    risk_id_limit = BULK_ACTION_MAX_RISK_IDS


class BulkActionFailedItemSerializer(serializers.Serializer):
    risk_id = serializers.CharField(label=gettext_lazy("Risk ID"))
    reason = serializers.CharField(label=gettext_lazy("失败原因"))


class BulkActionRespSerializer(serializers.Serializer):
    """批量操作统一返回：成功数 + 失败明细

    误报确认顺带加白时额外返回 ``whitelist_success_count``（加白成功数），
    加白失败的条目复用 ``failed`` 展示（reason 带“加白失败：”前缀）。
    """

    success_count = serializers.IntegerField(label=gettext_lazy("成功数量"), default=0)
    failed = BulkActionFailedItemSerializer(label=gettext_lazy("失败明细"), many=True, required=False, default=list)
    whitelist_success_count = serializers.IntegerField(label=gettext_lazy("加白成功数量"), required=False, default=0)


class BatchActionAvailabilitySerializer(serializers.Serializer):
    visible = serializers.BooleanField(label=gettext_lazy("是否展示"), required=False, default=True)
    enabled = serializers.BooleanField(label=gettext_lazy("是否可用"))
    disabled_reason = serializers.CharField(label=gettext_lazy("不可用原因"), required=False, allow_blank=True, default="")


class BatchActionsPreviewRespSerializer(serializers.Serializer):
    """预览接口返回：整体是否可批量 + 每个动作的可用性"""

    batch_enabled = serializers.BooleanField(label=gettext_lazy("是否可以批量执行"))
    batch_disabled_reason = serializers.CharField(
        label=gettext_lazy("整体不可批量原因"), required=False, allow_blank=True, default=""
    )
    actions = serializers.DictField(
        label=gettext_lazy("按动作的可用性"),
        child=BatchActionAvailabilitySerializer(),
        default=dict,
    )
    unique_strategy_id = serializers.IntegerField(
        label=gettext_lazy("选中风险唯一策略 ID"),
        required=False,
        allow_null=True,
    )
    scene_id = serializers.IntegerField(
        label=gettext_lazy("选中风险唯一场景 ID"),
        required=False,
        allow_null=True,
    )
    selected_count = serializers.IntegerField(label=gettext_lazy("选中数量"), default=0)


class RiskApproveCallbackReqSerializer(serializers.Serializer):
    callback_token = serializers.CharField(label=gettext_lazy("回调鉴权Token"))
    ticket = serializers.DictField(label=gettext_lazy("工单详情"))


class RiskStageEventSerializer(serializers.Serializer):
    round = serializers.IntegerField(min_value=1)
    node_id = serializers.CharField()
    action = serializers.CharField()
    timestamp = serializers.DateTimeField(default_timezone=datetime.timezone.utc)
    ambiguous = serializers.BooleanField()


class ExternalTimingSerializer(serializers.Serializer):
    external_id = serializers.CharField(allow_null=True)
    pa_id = serializers.IntegerField(allow_null=True)
    result = serializers.CharField(allow_null=True)
    external_started_at = serializers.DateTimeField(allow_null=True, default_timezone=datetime.timezone.utc)
    external_finished_at = serializers.DateTimeField(allow_null=True, default_timezone=datetime.timezone.utc)
    local_finished_at = serializers.DateTimeField(allow_null=True, default_timezone=datetime.timezone.utc)
    sync_source = serializers.CharField(allow_null=True)
    terminal_reason = serializers.CharField(allow_null=True)
    external_duration_seconds = serializers.FloatField(min_value=0, allow_null=True)
    external_duration_reason = serializers.CharField(allow_null=True)
    sync_delay_seconds = serializers.FloatField(min_value=0, allow_null=True)
    sync_delay_reason = serializers.CharField(allow_null=True)
    entry_to_start_seconds = serializers.FloatField(min_value=0, allow_null=True)
    entry_to_start_reason = serializers.CharField(allow_null=True)
    completion_to_exit_seconds = serializers.FloatField(min_value=0, allow_null=True)
    completion_to_exit_reason = serializers.CharField(allow_null=True)


class RiskStatusTransitionSerializer(serializers.Serializer):
    external_status = serializers.CharField(required=False)
    node_id = serializers.CharField()
    timestamp = serializers.DateTimeField(default_timezone=datetime.timezone.utc)
    from_status = serializers.ChoiceField(choices=RiskStatus.choices)
    to_status = serializers.ChoiceField(choices=RiskStatus.choices)


class RiskStageSerializer(serializers.Serializer):
    external = ExternalTimingSerializer(allow_null=True)
    round = serializers.IntegerField(min_value=1)
    attempt = serializers.IntegerField(min_value=1)
    node_id = serializers.CharField()
    stage = serializers.ChoiceField(choices=RiskStatus.choices + RiskStage.choices)
    entered_at = serializers.DateTimeField(allow_null=True, default_timezone=datetime.timezone.utc)
    exited_at = serializers.DateTimeField(allow_null=True, default_timezone=datetime.timezone.utc)
    duration_seconds = serializers.FloatField(min_value=0, allow_null=True)
    elapsed_seconds = serializers.FloatField(min_value=0, allow_null=True)
    reason = serializers.CharField(allow_null=True)


class RiskStageRoundSerializer(serializers.Serializer):
    round = serializers.IntegerField(min_value=1)
    started_at = serializers.DateTimeField(allow_null=True, default_timezone=datetime.timezone.utc)
    closed_at = serializers.DateTimeField(allow_null=True, default_timezone=datetime.timezone.utc)
    total_seconds = serializers.FloatField(min_value=0, allow_null=True)
    total_reason = serializers.CharField(allow_null=True)
    close_gap_seconds = serializers.FloatField(min_value=0, allow_null=True)
    close_gap_reason = serializers.CharField(allow_null=True)


class RiskStageTimelineSerializer(serializers.Serializer):
    risk_id = serializers.CharField()
    strategy_id = serializers.IntegerField()
    as_of = serializers.DateTimeField(default_timezone=datetime.timezone.utc)
    created_at = serializers.DateTimeField(allow_null=True, default_timezone=datetime.timezone.utc)
    creation_delay_seconds = serializers.FloatField(min_value=0, allow_null=True)
    creation_delay_reason = serializers.CharField(allow_null=True)
    rounds = RiskStageRoundSerializer(many=True)
    events = RiskStageEventSerializer(many=True)
    transitions = RiskStatusTransitionSerializer(many=True)
    stages = RiskStageSerializer(many=True)
    closed_at = serializers.DateTimeField(allow_null=True, default_timezone=datetime.timezone.utc)
    close_gap_seconds = serializers.FloatField(min_value=0, allow_null=True)
    close_gap_reason = serializers.CharField(allow_null=True)
    total_seconds = serializers.FloatField(min_value=0, allow_null=True)
    total_reason = serializers.CharField(allow_null=True)


class RiskStageDurationRequestSerializer(serializers.Serializer):
    pa_id = serializers.IntegerField(min_value=1, required=False)
    is_test = serializers.BooleanField(default=False)
    as_of = serializers.DateTimeField(default=timezone.now, default_timezone=datetime.timezone.utc)
    risk_id = serializers.CharField(max_length=255, required=False)
    strategy_id = serializers.IntegerField(min_value=1, required=False)
    created_from = serializers.DateTimeField(required=False, default_timezone=datetime.timezone.utc)
    created_to = serializers.DateTimeField(required=False, default_timezone=datetime.timezone.utc)
    stage = serializers.ChoiceField(choices=RiskStatus.choices + RiskStage.choices, required=False)
    result = serializers.CharField(required=False)
    sync_source = serializers.CharField(required=False)

    def validate(self, attrs):
        if "risk_id" in attrs and ("created_from" in attrs or "created_to" in attrs):
            raise serializers.ValidationError(gettext_lazy("单据时间线不支持建单时间范围"))
        if "created_from" in attrs and "created_to" in attrs and attrs["created_from"] >= attrs["created_to"]:
            raise serializers.ValidationError(gettext_lazy("建单起始时间必须早于结束时间"))
        return attrs
