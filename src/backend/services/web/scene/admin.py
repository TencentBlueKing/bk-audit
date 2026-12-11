# -*- coding: utf-8 -*-

from uuid import UUID

from django import forms
from django.contrib import admin
from django.utils.translation import gettext_lazy

from services.web.scene.binding_validation import assert_binding_relation_integrity
from services.web.scene.constants import (
    BindingType,
    ResourceVisibilityType,
    VisibilityScope,
)
from services.web.scene.models import (
    ResourceBinding,
    ResourceBindingScene,
    ResourceBindingSystem,
    Scene,
    SceneDataTable,
    ScenePermissionApplication,
    SceneSystem,
)
from services.web.tool.models import ToolDataSource


@admin.register(Scene)
class SceneAdmin(admin.ModelAdmin):
    list_display = [
        "scene_id",
        "name",
        "status",
        "iam_manager_group_id",
        "iam_viewer_group_id",
        "is_deleted",
        "updated_at",
    ]
    list_filter = ["status", "is_deleted"]
    search_fields = ["name", "description"]
    readonly_fields = ["created_by", "created_at", "updated_by", "updated_at"]

    def get_queryset(self, request):
        """后台需要能看到软删除场景，便于手动恢复。"""
        return Scene._objects.all()

    def delete_model(self, request, obj):
        """后台删除也必须走软删除，避免绕过 Scene.delete() 造成级联硬删。"""
        obj.delete()

    def delete_queryset(self, request, queryset):
        """后台批量删除使用软删除语义。"""
        for obj in queryset:
            obj.delete()


@admin.register(SceneSystem)
class SceneSystemAdmin(admin.ModelAdmin):
    list_display = ["id", "scene", "system_id", "is_all_systems", "updated_at"]
    list_filter = ["is_all_systems"]
    search_fields = ["scene__name", "system_id"]
    readonly_fields = ["created_by", "created_at", "updated_by", "updated_at"]


@admin.register(SceneDataTable)
class SceneDataTableAdmin(admin.ModelAdmin):
    list_display = ["id", "scene", "table_id", "updated_at"]
    list_filter = ["scene"]
    search_fields = ["scene__name", "table_id"]
    readonly_fields = ["created_by", "created_at", "updated_by", "updated_at"]


class ResourceBindingAdminForm(forms.ModelForm):
    """维护数据源的场景授权，并把资源 UID 归一为标准格式。"""

    def clean(self):
        data = super().clean()
        if data.get("resource_type") != ResourceVisibilityType.TOOL_DATA_SOURCE:
            return data

        resource_id = data.get("resource_id")
        if resource_id:
            try:
                uid = UUID(resource_id)
            except ValueError:
                self.add_error("resource_id", gettext_lazy("请输入有效的数据源 UID。"))
            else:
                if not ToolDataSource.objects.filter(uid=uid).exists():
                    self.add_error("resource_id", gettext_lazy("数据源不存在。"))
                else:
                    data["resource_id"] = str(uid)
        if data.get("binding_type") != BindingType.PLATFORM_BINDING:
            self.add_error("binding_type", gettext_lazy("数据源必须使用平台级绑定。"))
        if data.get("visibility_type") not in {VisibilityScope.SPECIFIC_SCENES, VisibilityScope.ALL_SCENES}:
            self.add_error("visibility_type", gettext_lazy("请选择指定场景或全部场景。"))
        if self.instance.pk and self.instance.binding_systems.exists():
            self.add_error("resource_type", gettext_lazy("数据源不得绑定系统，请先删除已有系统关联。"))
        return data


class DataSourceBindingScenesFormSet(forms.BaseInlineFormSet):
    def clean(self):
        super().clean()
        if self.instance.resource_type != ResourceVisibilityType.TOOL_DATA_SOURCE or any(self.errors):
            return
        scenes = [
            form.cleaned_data["scene"]
            for form in self.forms
            if form.cleaned_data.get("scene") and not form.cleaned_data.get("DELETE")
        ]
        try:
            assert_binding_relation_integrity(self.instance, scene_count=len(scenes), system_count=0)
        except ValueError as error:
            raise forms.ValidationError(str(error)) from error


class DataSourceBindingScenesInline(admin.TabularInline):
    model = ResourceBindingScene
    formset = DataSourceBindingScenesFormSet
    extra = 1


@admin.register(ResourceBinding)
class ResourceBindingAdmin(admin.ModelAdmin):
    form = ResourceBindingAdminForm
    inlines = [DataSourceBindingScenesInline]
    list_display = ["id", "resource_type", "resource_id", "binding_type", "visibility_type", "updated_at"]
    list_filter = ["resource_type", "binding_type", "visibility_type"]
    search_fields = ["resource_id"]
    readonly_fields = ["created_by", "created_at", "updated_by", "updated_at"]

    def get_inlines(self, request, obj=None):
        if request.method == "POST":
            return self.inlines if request.POST.get("resource_type") == ResourceVisibilityType.TOOL_DATA_SOURCE else []
        if obj and obj.resource_type != ResourceVisibilityType.TOOL_DATA_SOURCE:
            return []
        return self.inlines


@admin.register(ResourceBindingScene)
class ResourceBindingSceneAdmin(admin.ModelAdmin):
    list_display = ["id", "binding", "scene", "updated_at"]
    list_filter = ["scene", "binding__resource_type", "binding__binding_type"]
    search_fields = ["scene__name", "binding__resource_id"]
    readonly_fields = ["created_by", "created_at", "updated_by", "updated_at"]

    def get_queryset(self, request):
        # 共享来源的场景授权由父表单整体校验，独立列表不能移走最后一个场景。
        return super().get_queryset(request).exclude(binding__resource_type=ResourceVisibilityType.TOOL_DATA_SOURCE)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "binding":
            kwargs["queryset"] = ResourceBinding.objects.exclude(resource_type=ResourceVisibilityType.TOOL_DATA_SOURCE)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)


class ResourceBindingSystemAdminForm(forms.ModelForm):
    def clean_binding(self):
        binding = self.cleaned_data["binding"]
        if binding.resource_type == ResourceVisibilityType.TOOL_DATA_SOURCE:
            raise forms.ValidationError(gettext_lazy("数据源只能绑定场景。"))
        return binding


@admin.register(ResourceBindingSystem)
class ResourceBindingSystemAdmin(admin.ModelAdmin):
    form = ResourceBindingSystemAdminForm
    list_display = ["id", "binding", "system_id", "updated_at"]
    list_filter = ["binding__resource_type", "binding__binding_type"]
    search_fields = ["system_id", "binding__resource_id"]
    readonly_fields = ["created_by", "created_at", "updated_by", "updated_at"]


@admin.register(ScenePermissionApplication)
class ScenePermissionApplicationAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "scene",
        "applicant",
        "role",
        "status",
        "grant_status",
        "itsm_sn",
        "grant_method",
        "retry_count",
        "reject_reason",
        "created_at",
    ]
    list_filter = ["status", "grant_status", "role"]
    search_fields = ["applicant", "itsm_sn", "scene__name"]
    readonly_fields = [
        "created_at",
        "created_by",
        "updated_at",
        "updated_by",
        "finished_at",
        "grant_error",
        "grant_method",
        "retry_count",
        "itsm_ticket_id",
    ]
