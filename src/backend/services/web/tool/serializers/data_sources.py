"""共享数据源目录、参数和候选查询契约。"""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from services.web.common.serializers import OptionalScopeQuerySerializer
from services.web.tool.constants import FieldCategory
from services.web.tool.serializers.fields import ToolManagementRequestSerializer


class ToolDataSourceListRequestSerializer(ToolManagementRequestSerializer):
    namespace = serializers.CharField(max_length=255)


class ToolDataSourceParameterOriginSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["builtin", "platform"])
    field_category = serializers.ChoiceField(
        choices=FieldCategory.choices,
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
    value_type = serializers.CharField(
        required=False, allow_blank=True, trim_whitespace=False, help_text="兼容旧配置的可选元数据，不参与类型推导。"
    )
    required = serializers.BooleanField()
    source = ToolDataSourceParameterOriginSerializer()
    split_config = ToolDataSourceSplitSerializer(required=False)

    class Meta:
        list_serializer_class = ToolDataSourceParameterListSerializer

    def validate(self, attrs):
        source = attrs["source"]
        category = source.get("field_category")
        if category == FieldCategory.TIME_RANGE_SELECT:
            if "split_config" not in attrs or "multiple" in source:
                raise serializers.ValidationError("时间区间需要起止参数名，不能声明多选。")
        elif "split_config" in attrs:
            raise serializers.ValidationError("只有时间区间可以声明起止参数名。")
        if source.get("multiple") and category not in (FieldCategory.PERSON_SELECT, FieldCategory.MULTISELECT):
            raise serializers.ValidationError("仅人员选择器和多选下拉支持多选。")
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
    parent_values = serializers.DictField(required=False, help_text="仅正式候选。按工具 raw_name 补充上级候选需要、且 params 未绑定的可见字段值。")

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
        elif "parent_values" in attrs:
            raise serializers.ValidationError({"parent_values": "仅已保存工具查询支持补充上级依赖。"})
        return attrs


@extend_schema_field({"oneOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"}]})
class ToolDataSourceCandidateValueField(serializers.JSONField):
    """保留候选值的原始 JSON 标量类型，供依赖查询和正式执行回传。"""


class ToolDataSourceCandidateSerializer(serializers.Serializer):
    value = ToolDataSourceCandidateValueField()
    label = serializers.CharField(help_text="展示文本，数据源标签为空时使用 value 的文本形式")


class ToolDataSourceQueryResponseSerializer(serializers.Serializer):
    items = ToolDataSourceCandidateSerializer(many=True)
