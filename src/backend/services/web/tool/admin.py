# -*- coding: utf-8 -*-

import json

from django import forms
from django.contrib import admin
from django.utils.translation import gettext, gettext_lazy

from core.exceptions import ValidationError
from services.web.tool.constants import ToolDisplayPurpose, ToolTypeEnum
from services.web.tool.data_sources import ToolDataSources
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

    def save_model(self, request, obj, form, change):
        if form.changed_data:
            obj.save(update_fields=form.changed_data)


@admin.register(ToolExecution)
class ToolExecutionAdmin(ExecutionRecordAdmin):
    list_display = ["uid", "tool_uid", "namespace", "source", "execution_mode", "status", "created_by", "created_at"]
    list_filter = ["namespace", "source", "execution_mode", "status", "is_deleted"]
    search_fields = ["=uid", "tool_uid", "created_by"]
    readonly_fields = ["uid", "created_by", "created_at", "updated_by", "updated_at"]

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        # 用打开页面时的值判断改动，避免保存其他字段时把 Worker 刚更新的状态、租约或结果写回旧值。
        if db_field.name in {"status", "message", "finished_at", "next_poll_at", "context_data", "output_data"}:
            kwargs["show_hidden_initial"] = True
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def get_queryset(self, request):
        return ToolExecution._objects.all()


@admin.register(ToolExecutionAttachment)
class ToolExecutionAttachmentAdmin(ExecutionRecordAdmin):
    list_display = ["uid", "execution", "filename", "content_type", "size_bytes"]
    list_filter = ["content_type"]
    search_fields = ["=uid", "=execution__uid", "filename"]
    readonly_fields = ["uid"]
    raw_id_fields = ["execution"]
    list_select_related = ["execution"]

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        # 软删除不会解绑附件，编辑文件信息时仍需识别原执行记录。
        if db_field.name == "execution":
            kwargs["queryset"] = ToolExecution._objects.all()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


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
