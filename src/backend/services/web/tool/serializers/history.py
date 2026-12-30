"""工具执行历史和附件的请求与结果契约。"""

from django.utils.translation import gettext_lazy
from rest_framework import serializers

from core.serializers import SortListField
from services.web.common.constants import ScopeType
from services.web.common.serializers import OptionalScopeQuerySerializer
from services.web.tool.constants import (
    ToolExecutionMode,
    ToolExecutionSource,
    ToolExecutionStatus,
)


class ToolFileMetadataSerializer(serializers.Serializer):
    filename = serializers.CharField()
    content_type = serializers.CharField()
    size_bytes = serializers.IntegerField(min_value=0)


class ToolAttachmentMetadataSerializer(ToolFileMetadataSerializer):
    attachment_id = serializers.UUIDField()
    previewable = serializers.BooleanField(help_text="当前环境是否允许内联预览。CSV 和 PDF 默认仅下载，PDF 导出能力另见 export_formats。")
    export_formats = serializers.ListField(
        child=serializers.ChoiceField(choices=["pdf"]), help_text="可用的导出格式，空列表表示只支持源文件下载。"
    )


class ToolExecutionListRequestSerializer(OptionalScopeQuerySerializer):
    namespace = serializers.CharField(max_length=255)
    sort = SortListField(
        allowed_fields=("submitted_at", "duration_ms"),
        help_text=gettext_lazy("按提交时间 submitted_at、耗时 duration_ms 排序，前缀 - 表示降序。默认 -submitted_at，可用逗号分隔。"),
    )
    source = serializers.ChoiceField(choices=ToolExecutionSource.choices, required=False)
    tool_uid = serializers.CharField(max_length=64, required=False)
    execution_mode = serializers.ChoiceField(choices=ToolExecutionMode.choices, required=False)
    scope_type = serializers.ChoiceField(
        choices=[*ScopeType.choices, ("", gettext_lazy("无范围"))],
        required=False,
        allow_blank=True,
        help_text=gettext_lazy("省略表示不按范围过滤。空字符串表示无范围的调试记录。"),
    )

    def validate(self, attrs):
        if attrs.get("scope_type") == "":
            if attrs.get("scope_id"):
                raise serializers.ValidationError({"scope_id": "无范围记录没有 scope_id。"})
            attrs["scope_id"] = ""
            return attrs
        attrs = super().validate(attrs)
        if attrs.get("scope_type") in (ScopeType.CROSS_SCENE, ScopeType.CROSS_SYSTEM):
            attrs["scope_id"] = ""
        return attrs


class ToolExecutionDetailRequestSerializer(serializers.Serializer):
    namespace = serializers.CharField(max_length=255)
    execution_id = serializers.UUIDField()


class ToolExecutionInputSummarySerializer(serializers.Serializer):
    raw_name = serializers.CharField()
    display_name = serializers.CharField(allow_blank=True, help_text="历史显示名可为空，展示时回退到 raw_name")
    hidden = serializers.BooleanField()
    refillable = serializers.BooleanField()
    value = serializers.JSONField(required=False, allow_null=True)

    @staticmethod
    def _hide_value(data):
        if data["hidden"]:
            data.pop("value", None)
            data["refillable"] = False
        return data

    def validate(self, attrs):
        return self._hide_value(attrs)

    def to_representation(self, instance):
        return self._hide_value(super().to_representation(instance))


class ToolExecutionListItemSerializer(serializers.Serializer):
    execution_id = serializers.UUIDField()
    source = serializers.ChoiceField(choices=ToolExecutionSource.choices)
    tool_uid = serializers.CharField(max_length=64, allow_blank=True)
    scope_type = serializers.ChoiceField(choices=[*ScopeType.choices, ("", gettext_lazy("无范围"))], allow_blank=True)
    scope_id = serializers.CharField(allow_blank=True)
    execution_mode = serializers.ChoiceField(choices=ToolExecutionMode.choices)
    status = serializers.ChoiceField(choices=ToolExecutionStatus.choices)
    submitted_at = serializers.DateTimeField(format="iso-8601")
    duration_ms = serializers.IntegerField(min_value=0)
    message = serializers.CharField(allow_blank=True)
    input_summary = ToolExecutionInputSummarySerializer(many=True)


class UpstreamResponseSerializer(serializers.Serializer):
    http_status = serializers.IntegerField(allow_null=True, help_text="上游 HTTP 状态码，未取得响应时为空")
    response = serializers.JSONField(required=False, allow_null=True, help_text="上游原始 JSON，保留任务 ID 和业务状态。接入方须避免返回敏感信息")
    response_bytes = serializers.IntegerField(required=False, help_text="原始 JSON 字节数")
    response_truncated = serializers.BooleanField(required=False, help_text="排查副本超限时省略正文")


class ExecutionResponsesSerializer(serializers.Serializer):
    submit = UpstreamResponseSerializer(required=False, help_text="同步调用或异步提交")
    poll = UpstreamResponseSerializer(required=False, help_text="最近一次轮询")


class ToolExecutionDetailResponseSerializer(ToolExecutionListItemSerializer):
    updated_at = serializers.DateTimeField(format="iso-8601")
    finished_at = serializers.DateTimeField(format="iso-8601", allow_null=True)
    upstream_response = ExecutionResponsesSerializer(help_text="仅供排查，上线前的历史记录返回空对象")
    result = serializers.JSONField(allow_null=True, help_text="异步成功默认返回完整 JSON，显式配置 result_path 时返回对应字段")
    attachments = ToolAttachmentMetadataSerializer(many=True)


class ToolExecutionAttachmentRequestSerializer(serializers.Serializer):
    namespace = serializers.CharField(max_length=255)
    attachment_id = serializers.UUIDField()
    export_format = serializers.ChoiceField(
        choices=["pdf"], required=False, help_text="指定 pdf 时强制下载，不传则按 disposition 返回源文件。"
    )
    disposition = serializers.ChoiceField(
        choices=["inline", "attachment"],
        default="attachment",
        help_text="默认下载源文件。仅 previewable=true 时 inline 生效，否则仍按 attachment 下载。",
    )
