# -*- coding: utf-8 -*-

import json

from django import forms
from django.contrib import admin
from django.utils.translation import gettext_lazy

from services.web.tool.constants import ToolDisplayPurpose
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
    """只查看运行时记录，避免后台改写执行或产物状态。"""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ToolExecution)
class ToolExecutionAdmin(ExecutionRecordAdmin):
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
        "is_deleted",
        "created_by",
        "created_at",
        "updated_by",
        "updated_at",
        "finished_at",
        "next_poll_at",
        "deadline_at",
    ]
    readonly_fields = fields

    def get_queryset(self, request):
        return ToolExecution._objects.all()


@admin.register(ToolExecutionAttachment)
class ToolExecutionAttachmentAdmin(ExecutionRecordAdmin):
    list_display = ["uid", "execution", "filename", "content_type", "size_bytes"]
    list_filter = ["content_type"]
    search_fields = ["=uid", "=execution__uid", "filename"]
    fields = list_display
    readonly_fields = fields
    list_select_related = ["execution"]


class ToolDataSourceAdminForm(forms.ModelForm):
    def clean_parameter_schema(self):
        schema = self.cleaned_data["parameter_schema"]
        if schema is None and not self.data.get(self.add_prefix("parameter_schema")):
            return []
        serializer = ToolDataSourceParameterSerializer(data=schema, many=True)
        if not serializer.is_valid():
            raise forms.ValidationError(json.dumps(serializer.errors, ensure_ascii=False))
        return list(serializer.data)


@admin.register(ToolDataSource)
class ToolDataSourceAdmin(admin.ModelAdmin):
    form = ToolDataSourceAdminForm
    list_display = ["uid", "namespace", "name", "is_enabled", "updated_at"]
    list_filter = ["namespace", "is_enabled"]
    search_fields = ["=uid", "name"]
    readonly_fields = ["uid", "created_by", "created_at", "updated_by", "updated_at"]

    def has_delete_permission(self, request, obj=None):
        # 使用停用保留工具配置和场景授权引用。
        return False
