"""工具执行和试调的请求与结果契约。"""

from django.utils.translation import gettext_lazy
from drf_spectacular.utils import PolymorphicProxySerializer, extend_schema_field
from rest_framework import serializers

from services.web.common.caller_permission import CALLER_RESOURCE_TYPE_CHOICES
from services.web.common.serializers import OptionalScopeQuerySerializer
from services.web.tool.constants import (
    INVALID_POLL_PATH_MESSAGE,
    ApiDebugStage,
    ApiToolConfig,
    ApiToolErrorType,
    ApiToolRequestConfig,
    ApiToolTrialConfig,
    ApiVariablePosition,
    SQLDataSearchConfig,
    ToolExecutionMode,
    ToolExecutionStatus,
    ToolTypeEnum,
    api_request_origin,
    is_valid_poll_path_value,
)
from services.web.tool.executor.model import (
    APIToolExecuteParams,
    ApiToolExecuteResult,
    BkVisionExecuteResult,
    DataSearchToolExecuteParams,
    DataSearchToolExecuteResult,
    SmartPageExecuteParams,
    SmartPageExecuteResult,
    ToolVariable,
)
from services.web.tool.serializers.fields import (
    ToolContractVariants,
    ToolManagementRequestSerializer,
    parse_api_tool_config,
)
from services.web.tool.serializers.history import (
    ToolAttachmentMetadataSerializer,
    ToolFileMetadataSerializer,
)


# 针对 params 字段的多态 Schema 定义
@extend_schema_field(
    ToolContractVariants(
        component_name='ToolParamsPoly',
        serializers=[
            APIToolExecuteParams,
            DataSearchToolExecuteParams,
            SmartPageExecuteParams,
        ],
        resource_type_field_name=None,
    )
)
class ToolParamsField(serializers.DictField):
    """
    自定义字段，用于支持多态文档生成
    """


@extend_schema_field(
    PolymorphicProxySerializer(
        component_name='ToolResultPoly',
        serializers=[
            DataSearchToolExecuteResult,
            ApiToolExecuteResult,
            BkVisionExecuteResult,
            SmartPageExecuteResult,
        ],
        resource_type_field_name=None,
    )
)
class ToolResultField(serializers.DictField):
    """
    自定义字段，用于支持多态执行结果文档
    """

    pass


class ExecuteToolReqSerializer(serializers.Serializer):
    uid = serializers.CharField()
    params = ToolParamsField(label=gettext_lazy("工具执行参数"))
    caller_resource_type = serializers.ChoiceField(required=False, choices=CALLER_RESOURCE_TYPE_CHOICES)
    caller_resource_id = serializers.CharField(required=False, allow_blank=True)
    drill_field = serializers.CharField(required=False, allow_blank=True)
    event_start_time = serializers.CharField(required=False, allow_blank=True)
    event_end_time = serializers.CharField(required=False, allow_blank=True)


class _ExplicitBooleanField(serializers.BooleanField):
    """表单和 JSON 一致保留布尔字段的缺省状态。"""

    default_empty_html = serializers.empty


class WebExecuteToolRequestSerializer(ExecuteToolReqSerializer, OptionalScopeQuerySerializer):
    namespace = serializers.CharField(required=False, max_length=255)
    record_history = _ExplicitBooleanField(required=False, help_text=gettext_lazy("广场主动查询为 true，分页为 false，省略兼容原调用。"))


class ExecuteToolRespSerializer(serializers.Serializer):
    data = ToolResultField(label=gettext_lazy("执行结果"))
    tool_type = serializers.ChoiceField(choices=ToolTypeEnum.choices)


class ToolSyncExecutionResultSerializer(serializers.Serializer):
    execution_id = serializers.UUIDField()
    status_code = serializers.IntegerField(min_value=100, max_value=599)
    err_type = serializers.ChoiceField(choices=[ApiToolErrorType.REQUEST_ERROR], required=False)
    message = serializers.CharField(required=False, help_text=gettext_lazy("同步请求、响应解析或附件转存失败时的提示"))
    result = serializers.JSONField(required=False, allow_null=True)
    attachments = ToolAttachmentMetadataSerializer(many=True)


class ToolAsyncExecutionResultSerializer(serializers.Serializer):
    response_mode = serializers.ChoiceField(choices=[ToolExecutionMode.ASYNC])
    execution_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=ToolExecutionStatus.choices)
    message = serializers.CharField(allow_blank=True, help_text=gettext_lazy("即时失败说明。提交中或处理中为空。"))


class ToolApiTrialResultSerializer(serializers.Serializer):
    debug_stage = serializers.ChoiceField(choices=[ApiDebugStage.SUBMIT, ApiDebugStage.POLL])
    http_status = serializers.IntegerField(min_value=100, max_value=599)
    result = serializers.JSONField(allow_null=True)
    attachments = ToolFileMetadataSerializer(many=True)


@extend_schema_field(
    ToolContractVariants(
        component_name="WebToolResult",
        serializers=[
            DataSearchToolExecuteResult,
            ApiToolExecuteResult,
            BkVisionExecuteResult,
            SmartPageExecuteResult,
            ToolSyncExecutionResultSerializer,
            ToolAsyncExecutionResultSerializer,
        ],
        resource_type_field_name=None,
    )
)
class WebToolResultField(ToolResultField):
    """旧结果保持原样，校验带执行标识的新结果。"""

    def to_internal_value(self, data):
        result = super().to_internal_value(data)
        if result.get("response_mode") == ToolExecutionMode.ASYNC:
            serializer = ToolAsyncExecutionResultSerializer(data=result)
        elif "execution_id" in result:
            serializer = ToolSyncExecutionResultSerializer(data=result)
        else:
            return result
        serializer.is_valid(raise_exception=True)
        return serializer.data


@extend_schema_field(
    ToolContractVariants(
        component_name="ToolDebugResult",
        serializers=[
            DataSearchToolExecuteResult,
            ApiToolExecuteResult,
            ToolSyncExecutionResultSerializer,
            ToolAsyncExecutionResultSerializer,
            ToolApiTrialResultSerializer,
        ],
        resource_type_field_name=None,
    )
)
class ToolDebugResultField(WebToolResultField):
    def to_internal_value(self, data):
        if isinstance(data, dict) and "debug_stage" in data:
            serializer = ToolApiTrialResultSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            return serializer.data
        return super().to_internal_value(data)


class WebExecuteToolResponseSerializer(ExecuteToolRespSerializer):
    data = WebToolResultField()


class ToolExecuteDebugResponseSerializer(ExecuteToolRespSerializer):
    data = ToolDebugResultField()


class ApiToolPollTrialParamSerializer(serializers.Serializer):
    position = serializers.ChoiceField(choices=ApiVariablePosition.choices)
    name = serializers.CharField(min_length=1)
    value = serializers.JSONField(help_text=gettext_lazy("非 null 的 JSON 值。路径参数只接受非空字符串或整数，且不能为 . 或 ..。"))

    def validate(self, attrs):
        if attrs["position"] == ApiVariablePosition.PATH and not is_valid_poll_path_value(attrs["value"]):
            raise serializers.ValidationError({"value": INVALID_POLL_PATH_MESSAGE})
        return attrs


class ApiToolDebugParamsSerializer(serializers.Serializer):
    tool_variables = ToolVariable.drf_serializer(many=True, required=False)
    debug_stage = serializers.ChoiceField(choices=ApiDebugStage.choices, default=ApiDebugStage.FULL)
    poll_params = ApiToolPollTrialParamSerializer(
        many=True, required=False, help_text=gettext_lazy("仅 poll 阶段使用。每个位置和参数名须恰好提供一个本次试调值。")
    )


@extend_schema_field(
    ToolContractVariants(
        component_name="ToolDebugParams",
        serializers=[ApiToolDebugParamsSerializer, DataSearchToolExecuteParams],
        resource_type_field_name=None,
    )
)
class ToolDebugParamsField(serializers.DictField):
    pass


@extend_schema_field(
    ToolContractVariants(
        component_name="ToolDebugConfig",
        serializers=[ApiToolConfig, ApiToolTrialConfig, SQLDataSearchConfig],
        resource_type_field_name=None,
    )
)
class ToolDebugConfigField(serializers.DictField):
    pass


class ToolExecuteDebugSerializer(ToolManagementRequestSerializer):
    namespace = serializers.CharField(required=False, max_length=255)
    uid = serializers.CharField(required=False, max_length=64, label=gettext_lazy("编辑中的工具 UID"))
    tool_type = serializers.ChoiceField(choices=ToolTypeEnum.choices, label=gettext_lazy("工具类型"))
    config = ToolDebugConfigField(
        label=gettext_lazy("工具配置"),
        help_text=gettext_lazy("full 使用完整工具配置，submit 和 poll 使用试调草稿。"),
    )
    params = ToolDebugParamsField(
        label=gettext_lazy("调试执行参数"),
        required=False,
        default=dict,
        help_text=gettext_lazy("与正式执行时一致的工具入参"),
    )

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if attrs["tool_type"] != ToolTypeEnum.API:
            return attrs
        params = attrs["params"]
        trial_params = ApiToolDebugParamsSerializer(data=params)
        trial_params.is_valid(raise_exception=True)
        stage = trial_params.validated_data["debug_stage"]
        if "debug_stage" in params:
            params["debug_stage"] = stage
        if stage != ApiDebugStage.POLL and "poll_params" in params:
            raise serializers.ValidationError({"params": "poll_params 仅在轮询试调使用。"})
        config = attrs["config"]
        if stage == ApiDebugStage.SUBMIT:
            parse_api_tool_config(config, ApiToolRequestConfig)
        elif stage == ApiDebugStage.POLL:
            trial = parse_api_tool_config(config, ApiToolTrialConfig)
            poll_params = trial_params.validated_data.get("poll_params")
            self._validate_poll_trial(trial, poll_params)
            params["poll_params"] = poll_params
        else:
            parse_api_tool_config(config, ApiToolConfig)
        return attrs

    @staticmethod
    def _validate_poll_trial(trial, poll_params):
        polling = trial.output_config.polling if trial.output_config else None
        path = "output_config.polling.poll_request"
        if not polling or not polling.poll_request:
            raise serializers.ValidationError({"config": {path: "轮询试调必须指定请求地址和参数。"}})
        poll_request = polling.poll_request
        try:
            origin = api_request_origin(trial.api_config.url)
        except ValueError:
            raise serializers.ValidationError({"config": {"api_config.url": "提交地址必须是有效的 HTTP(S) URL。"}}) from None
        if origin != api_request_origin(poll_request.url):
            raise serializers.ValidationError({"config": {f"{path}.url": "轮询 URL 必须与提交 URL 同源。"}})
        expected_params = {(param.position, param.name) for param in poll_request.parameters}
        provided = [(item["position"], item["name"]) for item in poll_params or ()]
        if poll_params is None or len(provided) != len(set(provided)) or set(provided) != expected_params:
            raise serializers.ValidationError({"params": "请为每个轮询参数的位置和名称填写且仅填写一个本次试调值。"})
