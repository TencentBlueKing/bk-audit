# -*- coding: utf-8 -*-

from django.contrib import admin
from django.test import RequestFactory

from services.web.tool.models import Tool


class TestToolAdmin:
    def test_tool_admin_allows_editing_existing_tool_fields(self):
        tool_admin = admin.site._registry[Tool]
        readonly_fields = tool_admin.get_readonly_fields(request=None, obj=object())

        assert "uid" not in readonly_fields
        assert "tool_type" not in readonly_fields
        assert "version" not in readonly_fields
        assert readonly_fields == ["created_at", "updated_at"]

    def test_display_purpose_uses_the_same_choices_for_all_tools(self):
        tool_admin = admin.site._registry[Tool]
        request = RequestFactory().get("/admin/tool/tool/add/")
        field = tool_admin.get_form(request).base_fields["display_purpose"]

        assert set(dict(field.choices)) == {"query", "analysis"}
        assert field.initial == "query"
        assert field.clean("analysis") == "analysis"
        assert "display_purpose" in tool_admin.list_filter
