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
from services.web.tool.serializer_history import (
    ToolExecutionAttachmentRequestSerializer,
    ToolExecutionDetailRequestSerializer,
    ToolExecutionDetailResponseSerializer,
    ToolExecutionListItemSerializer,
    ToolExecutionListRequestSerializer,
)

from .resource_base import _ToolExecutionContractResource


class _ToolExecutionReadResource(_ToolExecutionContractResource):
    bind_request = True

    def execution_access(self, data):
        return ToolExecutionAccess(data["namespace"], get_request_username(data.get("_request")))


class ListToolExecutions(_ToolExecutionReadResource):
    """List the current user's visible API-tool history."""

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

    name = gettext_lazy("查询工具执行详情")
    RequestSerializer = ToolExecutionDetailRequestSerializer
    ResponseSerializer = ToolExecutionDetailResponseSerializer

    def perform_request(self, validated_request_data):
        access = self.execution_access(validated_request_data)
        execution = access.get(validated_request_data["execution_id"])
        return execution_detail(execution, tool=access.tools.get(execution.tool_uid))


class DownloadToolExecutionAttachment(_ToolExecutionReadResource):
    """Download an attachment after checking its parent execution."""

    name = gettext_lazy("读取工具执行附件")
    RequestSerializer = ToolExecutionAttachmentRequestSerializer

    def perform_request(self, validated_request_data):
        attachment = self.execution_access(validated_request_data).get_attachment(
            validated_request_data["attachment_id"]
        )
        return attachment_response(
            attachment, validated_request_data["disposition"], validated_request_data.get("export_format")
        )
