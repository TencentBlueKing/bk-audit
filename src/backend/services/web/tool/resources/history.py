"""工具执行历史、详情和附件入口。"""

from django.utils import timezone
from django.utils.translation import gettext_lazy

from core.models import get_request_username
from services.web.tool import execution_history
from services.web.tool.execution_history import (
    ToolExecutionAccess,
    attachment_response,
    execution_detail,
)
from services.web.tool.serializers.history import (
    ToolExecutionAttachmentRequestSerializer,
    ToolExecutionDetailRequestSerializer,
    ToolExecutionDetailResponseSerializer,
    ToolExecutionListItemSerializer,
    ToolExecutionListRequestSerializer,
)

from .base import EXECUTION_ERRORS, _ToolExecutionContractResource


class _ToolExecutionReadResource(_ToolExecutionContractResource):
    bind_request = True

    def execution_access(self, data):
        return ToolExecutionAccess(data["namespace"], get_request_username(data.get("_request")))


class ListToolExecutions(_ToolExecutionReadResource):
    """List the current user's visible API-tool history."""

    openapi_summary = "查询执行历史"
    openapi_description = "仅返回当前登录人的可访问记录。按 source、工具和范围筛选。默认按提交时间倒序。用 sort=-duration_ms,-submitted_at 按耗时倒序，再按提交时间倒序。"

    name = gettext_lazy("查询工具执行历史")
    RequestSerializer = ToolExecutionListRequestSerializer
    ResponseSerializer = ToolExecutionListItemSerializer
    many_response_data = True

    def perform_request(self, validated_request_data):
        return self.execution_access(validated_request_data).list_queryset(validated_request_data)

    def validate_response_data(self, response_data):
        # 先把 QuerySet 交给 ResourceRoute 分页，避免提前加载和序列化全部记录。
        return response_data

    def serialize_page(self, records):
        now = timezone.now()
        records = list(records)
        tools = execution_history.latest_tools({record.tool_uid for record in records if record.tool_uid})
        summaries = [
            execution_history.execution_summary(record, now, tool=tools.get(record.tool_uid)) for record in records
        ]
        return super().validate_response_data(summaries)


class GetToolExecution(_ToolExecutionReadResource):
    """Get a visible execution by its public UUID."""

    openapi_summary = "查看或恢复一次执行"
    openapi_description = (
        "切页或刷新后读同一个 execution_id。提交中或处理中继续读取；成功展示结果和附件；"
        "失败、超时或提交结果未知不自动重发。"
        "异步成功默认保留完整 JSON，显式配置 result_path 时仅提取展示结果。upstream_response 保留预算内的提交及最近轮询原文。"
    )

    name = gettext_lazy("查询工具执行详情")
    RequestSerializer = ToolExecutionDetailRequestSerializer
    ResponseSerializer = ToolExecutionDetailResponseSerializer

    def perform_request(self, validated_request_data):
        access = self.execution_access(validated_request_data)
        execution = access.get(validated_request_data["execution_id"])
        return execution_detail(execution, tool=access.tools.get(execution.tool_uid))


class DownloadToolExecutionAttachment(_ToolExecutionReadResource):
    """Download an attachment after checking its parent execution."""

    openapi_summary = "下载或预览执行附件"
    openapi_description = "按执行归属和当前权限校验。成功返回文件字节，缺省为下载，错误仍为 JSON。export_formats 包含 pdf 时可传 export_format=pdf 下载 PDF。"
    openapi_errors = {**EXECUTION_ERRORS, "500": "读取或校验已授权的附件失败"}
    openapi_binary_media_types = ("application/octet-stream", "application/pdf")

    name = gettext_lazy("读取工具执行附件")
    RequestSerializer = ToolExecutionAttachmentRequestSerializer

    def perform_request(self, validated_request_data):
        attachment = self.execution_access(validated_request_data).get_attachment(
            validated_request_data["attachment_id"]
        )
        return attachment_response(
            attachment, validated_request_data["disposition"], validated_request_data.get("export_format")
        )
