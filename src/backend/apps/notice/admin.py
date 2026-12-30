# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on
an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

from django.contrib import admin

from apps.notice.models import (
    NoticeConvergenceBucket,
    NoticeConvergenceRule,
    NoticeGroup,
    NoticeLogV2,
    NoticePlatformTemplate,
)


@admin.register(NoticeGroup)
class NoticeGroupAdmin(admin.ModelAdmin):
    list_display = [
        "group_id",
        "group_name",
        "group_member",
        "wecom_group_summary",
        "is_system",
        "description",
        "is_deleted",
    ]
    list_filter = ["is_deleted", "is_system"]
    search_fields = ["group_id", "group_name"]

    def wecom_group_summary(self, obj):
        groups = obj.wecom_groups or []
        return ", ".join(
            str(item.get("chat_id") or item.get("name") or "") for item in groups if isinstance(item, dict)
        )


@admin.register(NoticeLogV2)
class NoticeLogV2Admin(admin.ModelAdmin):
    list_display = [
        "id",
        "relate_type",
        "relate_id",
        "agg_key",
        "msg_type",
        "receivers",
        "original_receivers",
        "title",
        "create_at",
        "schedule_at",
        "schedule_result",
        "event_type",
        "converge_status",
        "is_test",
        "dedup_key",
    ]
    list_filter = ["relate_type", "schedule_result", "event_type", "converge_status", "is_test"]
    search_fields = ["title", "agg_key", "relate_id", "dedup_key"]
    ordering = ["-id"]


@admin.register(NoticeConvergenceRule)
class NoticeConvergenceRuleAdmin(admin.ModelAdmin):
    list_display = ["id", "name", "event_types", "window_minutes", "enabled", "updated_at"]
    list_filter = ["enabled"]
    search_fields = ["name"]
    ordering = ["id"]


@admin.register(NoticeConvergenceBucket)
class NoticeConvergenceBucketAdmin(admin.ModelAdmin):
    list_display = [
        "id",
        "event_type",
        "final_recipient",
        "channel",
        "scene_id",
        "status",
        "count",
        "window_start",
        "window_end",
        "updated_at",
    ]
    list_filter = ["event_type", "channel", "status"]
    search_fields = ["final_recipient", "active_key"]
    readonly_fields = [
        "id",
        "event_type",
        "final_recipient",
        "channel",
        "scene_id",
        "rule_snapshot",
        "notice_log_ids",
        "window_start",
        "window_end",
        "status",
        "active_key",
        "count",
        "updated_at",
    ]
    ordering = ["-id"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(NoticePlatformTemplate)
class NoticePlatformTemplateAdmin(admin.ModelAdmin):
    list_display = ["id", "template_type", "channel", "title", "updated_at"]
    list_filter = ["template_type", "channel"]
    search_fields = ["title", "body"]
    readonly_fields = ["created_at", "created_by", "updated_at", "updated_by"]
    ordering = ["template_type", "channel"]
