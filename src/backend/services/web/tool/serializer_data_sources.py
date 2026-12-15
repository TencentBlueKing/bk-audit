"""共享数据源目录、参数和候选查询契约。"""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from services.web.common.serializers import OptionalScopeQuerySerializer
from services.web.tool.constants import FieldCategory
from services.web.tool.serializer_fields import ToolManagementRequestSerializer


class ToolDataSourceListRequestSerializer(ToolManagementRequestSerializer):
    namespace = serializers.CharField(max_length=255)


class ToolDataSourceParameterOriginSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["builtin", "platform"])
    # 内置依赖尚无数字参数类型。限定本字段的选项，避免影响普通工具输入和平台候选原值。
    field_category = serializers.ChoiceField(
        choices=[choice for choice in FieldCategory.choices if choice[0] != FieldCategory.NUMBER_INPUT],
        required=False,
        error_messages={"invalid_choice": "数据源参数不支持内置字段类型 {input}。"},
    )
    multiple = serializers.BooleanField(required=False)
    uid = serializers.UUIDField(required=False)

    def validate(self, attrs):
        if attrs["kind"] == "builtin":
            if not attrs.get("field_category") or "uid" in attrs:
                raise serializers.ValidationError("内置来源需要内置字段类型。")
        elif "uid" not in attrs or "field_category" in attrs or "multiple" in attrs:
            raise serializers.ValidationError("平台来源需要平台数据源 UID。")
        return attrs


class ToolDataSourceSplitSerializer(serializers.Serializer):
    start_field = serializers.CharField()
    end_field = serializers.CharField()

    def validate(self, attrs):
        if attrs["start_field"] == attrs["end_field"]:
            raise serializers.ValidationError("起止参数名必须不同。")
        return attrs


class ToolDataSourceParameterListSerializer(serializers.ListSerializer):
    def validate(self, data):
        names = [item["name"] for item in data]
        if len(names) != len(set(names)):
            raise serializers.ValidationError("数据源参数名必须唯一。")
        bind_names = []
        for item in data:
            if split := item.get("split_config"):
                bind_names.extend((split["start_field"], split["end_field"]))
            else:
                bind_names.append(item["name"])
        if len(bind_names) != len(set(bind_names)):
            raise serializers.ValidationError("时间区间拆分后用于 SQL 绑定的参数名必须唯一。")
        return data


class ToolDataSourceParameterSerializer(serializers.Serializer):
    name = serializers.CharField()
    value_type = serializers.ChoiceField(choices=["string", "string_list", "time_range"])
    required = serializers.BooleanField()
    source = ToolDataSourceParameterOriginSerializer()
    split_config = ToolDataSourceSplitSerializer(required=False)

    class Meta:
        list_serializer_class = ToolDataSourceParameterListSerializer

    def validate(self, attrs):
        source = attrs["source"]
        if source["kind"] == "platform" and attrs["value_type"] != "string":
            raise serializers.ValidationError("平台数据源参数只支持单选标量声明。")
        category = source.get("field_category")
        if category == FieldCategory.TIME_RANGE_SELECT or attrs["value_type"] == "time_range":
            if (
                category != FieldCategory.TIME_RANGE_SELECT
                or attrs["value_type"] != "time_range"
                or "split_config" not in attrs
                or "multiple" in source
            ):
                raise serializers.ValidationError("时间区间需要时间范围来源及起止参数名，不能声明多选。")
        elif "split_config" in attrs:
            raise serializers.ValidationError("只有时间区间可以声明起止参数名。")
        elif attrs["value_type"] == "string_list":
            if category not in {FieldCategory.PERSON_SELECT, FieldCategory.MULTISELECT} or not source.get("multiple"):
                raise serializers.ValidationError("字符串列表仅支持声明为多选的人员选择器或下拉选择器。")
        elif source.get("multiple") or category == FieldCategory.MULTISELECT:
            raise serializers.ValidationError("字符串参数需要单选字段。")
        return attrs


class ToolDataSourceListItemSerializer(serializers.Serializer):
    uid = serializers.UUIDField()
    name = serializers.CharField()
    parameter_schema = ToolDataSourceParameterSerializer(many=True)


class ToolDataSourceQueryRequestSerializer(ToolManagementRequestSerializer, OptionalScopeQuerySerializer):
    namespace = serializers.CharField(max_length=255)
    uid = serializers.CharField(max_length=64, required=False)
    raw_name = serializers.CharField(required=False)
    data_source_uid = serializers.UUIDField(required=False)
    params = serializers.DictField()

    def to_internal_value(self, data):
        # 草稿按管理入口查询，即使页面附带浏览范围，也不能影响鉴权或校验。
        if isinstance(data, dict) and "data_source_uid" in data:
            data = {k: v for k, v in data.items() if k not in ("scope_type", "scope_id")}
        return super().to_internal_value(data)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        has_tool = "uid" in attrs or "raw_name" in attrs
        if has_tool:
            if "data_source_uid" in attrs:
                raise serializers.ValidationError("工具 UID 和数据源 UID 只能使用其中一种定位方式。")
            if "uid" not in attrs or "raw_name" not in attrs:
                raise serializers.ValidationError("已保存工具查询必须同时指定 uid 和 raw_name。")
            if not attrs.get("scope_type"):
                raise serializers.ValidationError({"scope_type": "已保存工具查询必须指定当前范围。"})
        elif "data_source_uid" not in attrs:
            raise serializers.ValidationError({"data_source_uid": "草稿查询必须指定数据源 UID。"})
        return attrs


@extend_schema_field({"oneOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"}]})
class ToolDataSourceCandidateValueField(serializers.JSONField):
    """保留候选值的原始 JSON 标量类型，供依赖查询和正式执行回传。"""


class ToolDataSourceCandidateSerializer(serializers.Serializer):
    value = ToolDataSourceCandidateValueField()
    label = serializers.CharField()


class ToolDataSourceQueryResponseSerializer(serializers.Serializer):
    items = ToolDataSourceCandidateSerializer(many=True)
