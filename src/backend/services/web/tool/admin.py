# -*- coding: utf-8 -*-

import json

from django import forms
from django.contrib import admin
from django.utils.translation import gettext, gettext_lazy

from core.exceptions import ValidationError
from services.web.tool.constants import (
    ToolDisplayPurpose,
    ToolExecutionMode,
    ToolExecutionStatus,
    ToolTypeEnum,
)
from services.web.tool.data_sources import ToolDataSources
from services.web.tool.execution_context import upstream_response
from services.web.tool.execution_state import finish_execution
from services.web.tool.executor.http_response import normalize_filename
from services.web.tool.models import (
    Tool,
    ToolDataSource,
    ToolExecution,
    ToolExecutionAttachment,
    ToolFavorite,
)
from services.web.tool.serializers import ToolDataSourceParameterSerializer


@admin.register(Tool)
class ToolAdmin(admin.ModelAdmin):
    list_display = ["uid", "name", "namespace", "tool_type", "display_purpose_label", "version", "updated_at"]
    search_fields = ["uid", "name", "namespace", "description"]
    list_filter = ["tool_type", "namespace", "display_purpose"]
    readonly_fields = ["created_at", "updated_at"]

    @admin.display(description=gettext_lazy("展示用途"), ordering="display_purpose")
    def display_purpose_label(self, obj):
        return ToolDisplayPurpose(obj.effective_display_purpose).label


@admin.register(ToolFavorite)
class ToolFavoriteAdmin(admin.ModelAdmin):
    list_display = ["tool_uid", "username", "created_at"]
    list_filter = ["username"]
    search_fields = ["tool_uid", "username"]


class ExecutionRecordAdmin(admin.ModelAdmin):
    """执行和附件只能由执行链路创建，后台维护时保留原始记录。"""

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ToolExecutionAdminForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "status" in self.fields:
            allowed = {ToolExecutionStatus.PROCESSING, ToolExecutionStatus.FAILED, ToolExecutionStatus.TIMED_OUT}
            self.fields["status"].choices = [
                (item.value, item.label) for item in ToolExecutionStatus if item in allowed
            ]
            self.fields["status"].help_text = gettext("人工结束仅停止本地轮询，不会取消上游任务。")
            # 下次轮询时间也用作派发租约，保存其他字段时不能写回打开页面时的旧值。
            self.fields["next_poll_at"].show_hidden_initial = True
            self.fields["next_poll_at"].required = True
            self.fields["deadline_at"].required = True
        if "finished_at" in self.fields:
            self.fields["finished_at"].required = True

    def clean(self):
        data = super().clean()
        if "status" in self.data and "status" not in self.fields:
            raise forms.ValidationError(gettext("任务状态已变化，请刷新后重试。"))
        if data.get("status") == ToolExecutionStatus.PROCESSING:
            due = data.get("next_poll_at") if "next_poll_at" in self.changed_data else self.instance.next_poll_at
            if due and data.get("deadline_at") and due > data["deadline_at"]:
                self.add_error("next_poll_at", gettext("下次轮询时间不能晚于截止时间。"))
        if data.get("finished_at") and data["finished_at"] < self.instance.created_at.replace(microsecond=0):
            self.add_error("finished_at", gettext("结束时间不能早于提交时间。"))
        return data


@admin.register(ToolExecution)
class ToolExecutionAdmin(ExecutionRecordAdmin):
    form = ToolExecutionAdminForm
    list_display = ["uid", "tool_uid", "namespace", "source", "execution_mode", "status", "created_by", "created_at"]
    list_filter = ["namespace", "source", "execution_mode", "status", "is_deleted"]
    search_fields = ["=uid", "tool_uid", "created_by"]
    fields = [
        "uid",
        "namespace",
        "tool_uid",
        "task_type",
        "source",
        "scope_type",
        "scope_id",
        "execution_mode",
        "status",
        "message",
        "is_deleted",
        "created_by",
        "created_at",
        "updated_by",
        "updated_at",
        "finished_at",
        "next_poll_at",
        "deadline_at",
        "input_data",
        "output_data",
        "upstream_requests",
        "upstream_responses",
    ]
    readonly_fields = [
        field
        for field in fields
        if field not in {"status", "message", "is_deleted", "finished_at", "next_poll_at", "deadline_at"}
    ]

    def get_readonly_fields(self, request, obj=None):
        if (
            obj
            and not obj.is_deleted
            and obj.execution_mode == ToolExecutionMode.ASYNC
            and obj.status == ToolExecutionStatus.PROCESSING
        ):
            return [*self.readonly_fields, "finished_at", "is_deleted"]
        if obj and obj.status not in (ToolExecutionStatus.SUBMITTING, ToolExecutionStatus.PROCESSING):
            return [*self.readonly_fields, "status", "next_poll_at", "deadline_at"]
        return self.fields

    def save_model(self, request, obj, form, change):
        if "status" in form.changed_data:
            finish_execution(obj, obj.status, message=obj.message)
        elif form.changed_data:
            obj.save(update_fields=form.changed_data)

    @admin.display(description=gettext_lazy("上游响应"))
    def upstream_responses(self, obj):
        return json.dumps(upstream_response(obj.context_data), ensure_ascii=False, indent=2)

    @admin.display(description=gettext_lazy("上游请求参数（不含认证头）"))
    def upstream_requests(self, obj):
        return json.dumps(
            {
                key: obj.context_data[key]["request"]
                for key in ("submit", "poll")
                if "request" in obj.context_data.get(key, {})
            },
            ensure_ascii=False,
            indent=2,
        )

    def get_queryset(self, request):
        # Admin 的修改请求在事务内执行，锁定最新记录后再校验状态，避免和 Worker 同时结束。
        records = ToolExecution._objects.all()
        return records.select_for_update() if request.method == "POST" else records


class ToolExecutionAttachmentAdminForm(forms.ModelForm):
    def clean_filename(self):
        name = self.cleaned_data["filename"]
        if name in {".", ".."} or normalize_filename(name, self.instance.content_type) != name:
            raise forms.ValidationError(gettext("请输入不含路径和控制字符的文件名。"))
        return name


@admin.register(ToolExecutionAttachment)
class ToolExecutionAttachmentAdmin(ExecutionRecordAdmin):
    list_display = ["uid", "execution", "filename", "content_type", "size_bytes"]
    list_filter = ["content_type"]
    search_fields = ["=uid", "=execution__uid", "filename"]
    form = ToolExecutionAttachmentAdminForm
    fields = list_display
    readonly_fields = ["uid", "execution", "content_type", "size_bytes"]
    list_select_related = ["execution"]


class ToolDataSourceAdminForm(forms.ModelForm):
    sql_template = forms.CharField(label=gettext_lazy("SQL 模板"), widget=forms.Textarea, required=False)

    def clean_parameter_schema(self):
        schema = self.cleaned_data["parameter_schema"]
        if schema is None and not self.data.get(self.add_prefix("parameter_schema")):
            return []
        serializer = ToolDataSourceParameterSerializer(data=schema, many=True)
        if not serializer.is_valid():
            raise forms.ValidationError(json.dumps(serializer.errors, ensure_ascii=False))
        return list(serializer.data)

    def clean(self):
        data = super().clean()
        template = data.get("sql_template")
        if not template and data.get("is_enabled"):
            self.add_error("sql_template", gettext("启用数据源前请填写 SQL 模板。"))
            return data
        if not {"namespace", "name", "parameter_schema"} <= data.keys():
            return data

        source = ToolDataSource(**{key: data[key] for key in ("namespace", "name", "parameter_schema", "sql_template")})
        sources = ToolDataSources(source.namespace, ())
        try:
            dependencies = sources.validate_template(source)
        except ValidationError as error:
            self.add_error("sql_template", str(error))
            return data
        existing = set(
            ToolDataSource.objects.filter(namespace=source.namespace, uid__in=dependencies).values_list(
                "uid", flat=True
            )
        )
        if dependencies - existing or self.instance.uid in dependencies:
            self.add_error("parameter_schema", gettext("平台依赖必须指向同一命名空间下的其他已有数据源。"))
        return data


@admin.register(ToolDataSource)
class ToolDataSourceAdmin(admin.ModelAdmin):
    form = ToolDataSourceAdminForm
    list_display = ["uid", "namespace", "name", "is_enabled", "referencing_tool_count", "updated_at"]
    list_filter = ["namespace", "is_enabled"]
    search_fields = ["=uid", "name"]
    readonly_fields = ["uid", "created_by", "created_at", "updated_by", "updated_at"]

    @admin.display(description=gettext_lazy("引用工具数"))
    def referencing_tool_count(self, obj):
        return (
            Tool.all_latest_tools()
            .filter(
                namespace=obj.namespace,
                tool_type=ToolTypeEnum.API,
                config__input_variable__contains=[{"data_source": {"uid": str(obj.uid)}}],
            )
            .count()
        )

    def has_delete_permission(self, request, obj=None):
        # 使用停用保留工具配置和场景授权引用。
        return False
